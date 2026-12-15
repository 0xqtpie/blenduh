"""Live Blender 5.3.1 test for blenduh.camera (Tool 5).

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_camera.py -- [out_dir]

Every DeprecationWarning is an error and any other recorded warning fails the run.
Exits 3 on the first failed check.
Framing is verified independently with ``bpy_extras.object_utils.world_to_camera_view``.
"""

import contextlib
import importlib.util
import inspect
import io
import json
import math
import os
import re
import sys
import tempfile
import time
import warnings

warnings.simplefilter("error", DeprecationWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "skills", "blender-production", "tools")
sys.path.insert(0, TOOLS)

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_camera_")
os.makedirs(OUT, exist_ok=True)

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from bpy_extras.object_utils import world_to_camera_view  # noqa: E402
from mathutils import Vector  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not cond:
        raise AssertionError(f"{name} {detail}")


def mesh_obj(name, build, collection):
    if name in bpy.data.objects:
        bpy.data.objects.remove(bpy.data.objects[name], do_unlink=True)
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.data.collections[collection].objects.link(obj)
    return obj


def box(sx, sy, sz, z0=0.0):
    def build(bm):
        bmesh.ops.create_cube(bm, size=1.0)
        for v in bm.verts:
            v.co = Vector((v.co.x * sx, v.co.y * sy, v.co.z * sz + z0 + sz / 2.0))
    return build


def cylinder(r, h, z0=0.0, seg=48):
    def build(bm):
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=seg, radius1=r, radius2=r, depth=h)
        for v in bm.verts:
            v.co.z += z0 + h / 2.0
    return build


def material(name, hex_color, rough):
    m = bpy.data.materials.new(name)
    bsdf = B.get_bsdf(m)
    B.set_bsdf_input(bsdf, "Base Color", hex_color)
    B.set_bsdf_input(bsdf, "Roughness", rough)
    return m


def area_light(name, loc, target, power, size):
    ld = bpy.data.lights.new(name, "AREA")
    ld.energy = power
    ld.size = size
    lo = bpy.data.objects.new(name, ld)
    bpy.data.collections["LIGHTS"].objects.link(lo)
    lo.location = loc
    lo.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    return lo


def eval_world_verts(objs):
    dg = bpy.context.evaluated_depsgraph_get()
    pts = []
    for o in objs:
        oe = o.evaluated_get(dg)
        me = oe.to_mesh()
        mw = oe.matrix_world.copy()
        pts.extend(mw @ v.co for v in me.vertices)
        oe.to_mesh_clear()
    return pts


def ndc(cam, pts):
    sc = bpy.context.scene
    bpy.context.view_layer.update()
    a = np.array([tuple(world_to_camera_view(sc, cam, p)) for p in pts])
    return a


def ndc_stats(cam, objs):
    a = ndc(cam, eval_world_verts(objs))
    sx, sy = a[:, 0].max() - a[:, 0].min(), a[:, 1].max() - a[:, 1].min()
    cx, cy = (a[:, 0].max() + a[:, 0].min()) / 2, (a[:, 1].max() + a[:, 1].min()) / 2
    return a, sx, sy, cx, cy


def set_res(w, h):
    r = bpy.context.scene.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = w, h, 100


def token_free(text, token):
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(token)}(?![A-Za-z0-9_])", text) is None


T0 = time.time()
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)

    import blenduh as B
    from blenduh import _compat as C
    CAM = importlib.import_module("blenduh.camera")  # B.camera is the verb, not the module

    print(f"== blenduh.camera live test  (Blender {bpy.app.version_string})  out={OUT}")
    B.new_scene(engine="CYCLES", seed=11)
    sc = bpy.context.scene

    # ---------------- scene: small product on a ground plane ----------------
    body = mesh_obj("Body", box(0.30, 0.20, 0.16), "HERO")
    bev = body.modifiers.new("Bevel", "BEVEL")
    bev.width, bev.segments = 0.01, 3
    knob = mesh_obj("Knob", cylinder(0.035, 0.04, z0=0.16), "HERO")
    knob.location.x = 0.07
    ground = mesh_obj("Ground", box(6.0, 6.0, 0.0001, z0=-0.0001), "SET")
    ground["blenduh_role"] = "backdrop"
    body.data.materials.append(material("BodyMat", "#3a6ea5", 0.35))
    knob.data.materials.append(material("KnobMat", "#c9c9c9", 0.25))
    ground.data.materials.append(material("GroundMat", "#2a2a2e", 0.8))
    area_light("Key", (0.9, -0.9, 1.0), (0, 0, 0.1), 140.0, 0.8)
    area_light("Fill", (-1.0, -0.6, 0.5), (0, 0, 0.1), 35.0, 1.2)
    HERO = [body, knob]
    check("hero objects resolve", sorted(o.name for o in B.hero_objects()) == ["Body", "Knob"])

    print("== 1. camera()")
    cam = B.camera()
    check("camera created + scene.camera", cam.type == "CAMERA" and sc.camera == cam and cam.name == "HeroCamera")
    cd = cam.data
    check("full-frame 36mm, 85mm, AUTO fit, 7 blades", cd.sensor_width == 36.0 and abs(cd.lens - 85.0) < 1e-6
          and cd.sensor_fit == "AUTO" and cd.dof.aperture_blades == 7)
    check("fstop=None -> DOF off, clip 0.02/500", not cd.dof.use_dof and abs(cd.clip_start - 0.02) < 1e-7
          and cd.clip_end == 500.0)
    check("linked to CAMERAS", [c.name for c in cam.users_collection] == ["CAMERAS"])
    cam2 = B.camera(fstop=4.0)
    check("idempotent rerun (same object, no .001)", cam2 == cam and
          [o.name for o in bpy.data.objects if o.type == "CAMERA"] == ["HeroCamera"]
          and [c.name for c in bpy.data.cameras] == ["HeroCamera"])
    check("explicit fstop enables DOF", cd.dof.use_dof and abs(cd.dof.aperture_fstop - 4.0) < 1e-6)
    cam = B.camera()

    print("== 2. frame(): landscape 16:9")
    set_res(1920, 1080)
    check("raw angle_y ignores aspect (why view_frame)", abs(math.degrees(cd.angle_y) - 2 * math.degrees(
        math.atan(24 / (2 * 85)))) < 1e-3)
    info = B.frame(cam)
    a, sx, sy, cx, cy = ndc_stats(cam, HERO)
    check("16:9 fill = 0.72 (world_to_camera_view)", abs(max(sx, sy) - 0.72) < 2e-3, f"sx={sx:.4f} sy={sy:.4f}")
    check("16:9 centred", abs(cx - 0.5) < 2e-3 and abs(cy - 0.5) < 2e-3, f"c=({cx:.4f},{cy:.4f})")
    check("16:9 nothing cropped", a[:, :2].min() >= 0 and a[:, :2].max() <= 1 and a[:, 2].min() > 0
          and not info["clipped_edge"])
    check("returned fill matches measurement", abs(info["fill_x"] - sx) < 1e-3 and abs(info["fill_y"] - sy) < 1e-3,
          f"{info['fill_x']:.4f}/{info['fill_y']:.4f}")
    check("return keys", all(k in info for k in ("distance", "fill_x", "fill_y", "clipped_edge",
                                                  "focus_distance", "fstop", "shift")))
    check("auto DOF: safe f/5.6..16 (no f/1.4 mush)", 5.6 <= info["fstop"] <= 16.0 and cd.dof.use_dof
          and cd.dof.focus_object is None and abs(cd.dof.focus_distance - info["focus_distance"]) < 1e-6,
          f"f/{info['fstop']} focus={info['focus_distance']:.3f}")
    check("clip_start in front of subject", cd.clip_start < a[:, 2].min(), f"{cd.clip_start} < {a[:, 2].min():.3f}")
    check("camera above ground", cam.matrix_world.translation.z >= 0.02)
    tx, ty = info["tan_half"]
    check("aspect-exact tan_half (16:9)", abs(tx / ty - 16 / 9) < 1e-6 and abs(tx - 18 / 85) < 1e-6)

    print("== 3. frame(): portrait 9:16")
    set_res(1080, 1920)
    info_p = B.frame(cam, fill_ratio=0.75)
    a, sx, sy, cx, cy = ndc_stats(cam, HERO)
    check("9:16 fill = 0.75", abs(max(sx, sy) - 0.75) < 2e-3, f"sx={sx:.4f} sy={sy:.4f}")
    check("9:16 centred + uncropped", abs(cx - 0.5) < 2e-3 and abs(cy - 0.5) < 2e-3
          and a[:, :2].min() >= 0 and a[:, :2].max() <= 1 and not info_p["clipped_edge"])
    tx, ty = info_p["tan_half"]
    check("AUTO fit uses sensor on long (vertical) side", abs(ty - 18 / 85) < 1e-6 and not info_p["horizontal_fit"])

    print("== 4. frame(): rule of thirds + shift aspect normalisation")
    set_res(1920, 1080)
    info_t = B.frame(cam, rule_of_thirds=(1 / 6, 1 / 12), fill_ratio=0.5)
    a, sx, sy, cx, cy = ndc_stats(cam, HERO)
    check("subject centre on right third", abs(cx - (0.5 + 1 / 6)) < 2e-3 and abs(cy - (0.5 + 1 / 12)) < 2e-3,
          f"c=({cx:.4f},{cy:.4f}) shift={info_t['shift']}")
    check("thirds offset not clamped / no crop", not info_t["rule_of_thirds_clamped"] and not info_t["clipped_edge"]
          and a[:, :2].min() >= 0 and a[:, :2].max() <= 1)
    info_c = B.frame(cam, rule_of_thirds=(0.45, 0.0), fill_ratio=0.72)
    a, sx, sy, cx, cy = ndc_stats(cam, HERO)
    check("extreme offset clamped -> still 4% margin", info_c["rule_of_thirds_clamped"]
          and a[:, 0].max() <= 1 - 0.04 + 2e-3 and not info_c["clipped_edge"], f"max_x={a[:, 0].max():.4f}")

    print("== 5. frame(): architectural 2-point tilt-shift")
    tower = mesh_obj("Tower", box(2.0, 2.0, 10.0), "SET")
    tower.location = (60.0, 60.0, 0.0)
    arch = B.camera("ArchCam", lens_mm=24.0, clip_start=0.1, clip_end=2000.0)
    info_a = B.frame(arch, targets=[tower], azimuth_deg=30.0, architectural_shift=True, auto_dof=False)
    fwd = -arch.matrix_world.col[2].xyz
    check("level camera (pitch 0)", abs(fwd.z) < 1e-9 and abs(info_a["pitch_deg"]) < 1e-7, f"fwd.z={fwd.z:.2e}")
    check("eye height 1.6 m", abs(arch.matrix_world.translation.z - 1.6) < 1e-5)
    mw = tower.matrix_world
    skew = []
    for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        bot, top = ndc(arch, [mw @ Vector((x, y, 0.0)), mw @ Vector((x, y, 10.0))])
        skew.append(abs(top[0] - bot[0]))
    check("vertical edges exactly parallel (0.0 skew)", max(skew) < 1e-6, f"max skew={max(skew):.2e}")
    check("recentred via positive shift_y", info_a["shift"][1] > 0.05 and abs(info_a["shift"][0]) < 0.2,
          f"shift={info_a['shift']}")
    a, sx, sy, cx, cy = ndc_stats(arch, [tower])
    check("arch fill 0.72 + centred + uncropped", abs(max(sx, sy) - 0.72) < 2e-3 and abs(cy - 0.5) < 2e-3
          and abs(cx - 0.5) < 2e-3 and not info_a["clipped_edge"], f"sx={sx:.4f} sy={sy:.4f} c=({cx:.4f},{cy:.4f})")
    B.frame(arch, targets=[tower], azimuth_deg=30.0, elevation_deg=-15.0, architectural_shift=False,
            auto_dof=False, keep_above_ground=False)
    bot, top = ndc(arch, [mw @ Vector((1, -1, 0.0)), mw @ Vector((1, -1, 10.0))])
    check("control: pitched camera converges verticals", abs(top[0] - bot[0]) > 1e-3, f"{abs(top[0] - bot[0]):.4f}")
    for n in ("ArchCam", "Tower"):
        B.remove_if_exists(n, "OBJECT")
    sc.camera = cam

    print("== 6. frame(): keep_above_ground + small-product f-stop")
    info_g = B.frame(cam, elevation_deg=-30.0)
    check("camera clamped >= ground + 2 cm", cam.matrix_world.translation.z >= 0.02 - 1e-6
          and info_g["camera_elevation_deg"] > -30.0 and not info_g["clipped_edge"],
          f"z={cam.matrix_world.translation.z:.4f} el={info_g['camera_elevation_deg']:.2f}")
    n, need, band = CAM._safe_fstop(0.10, 0.5, 85.0, 36.0)
    check("10 cm product at 0.5 m / 85 mm -> f/16 (not f/1.4)", n == 16.0 and need > 16.0, f"need f/{need:.1f}")
    n2, _, _ = CAM._safe_fstop(0.5, 6.0, 85.0, 36.0)
    check("large subject far away -> floor f/5.6", n2 == 5.6)
    info = B.frame(cam)  # back to the standard hero framing at 16:9
    set_res(960, 540)
    info = B.frame(cam)

    print("== 7. animate_camera()")
    orbit = B.camera("OrbitCam", lens_mm=50.0)
    B.frame(orbit, azimuth_deg=35.0)
    ctr = Vector(info["center"])
    an = B.animate_camera(orbit)
    ad, adc = orbit.animation_data, orbit.data.animation_data
    check("one shared action, OBJECT + CAMERA slots", an["shared_action"] and ad.action == adc.action
          and ad.action_slot.target_id_type == "OBJECT" and adc.action_slot.target_id_type == "CAMERA",
          f"{an['object_slot']} / {an['camera_slot']}")
    from bpy_extras import anim_utils
    cb_o = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
    cb_c = anim_utils.action_get_channelbag_for_slot(adc.action, adc.action_slot)
    paths_o = sorted((fc.data_path, fc.array_index) for fc in cb_o.fcurves)
    paths_c = sorted(fc.data_path for fc in cb_c.fcurves)
    check("OBJECT slot: location[3] + rotation_euler[3]", paths_o == [("location", i) for i in range(3)]
          + [("rotation_euler", i) for i in range(3)], str(paths_o))
    check("CAMERA slot: lens + dof.focus_distance", paths_c == ["dof.focus_distance", "lens"], str(paths_c))
    kps = [kp for fc in cb_o.fcurves for kp in fc.keyframe_points]
    check("AUTO_CLAMPED Bezier handles", all(kp.interpolation == "BEZIER" and kp.handle_left_type == "AUTO_CLAMPED"
                                             and kp.handle_right_type == "AUTO_CLAMPED" for kp in kps),
          f"{len(kps)} keys, step {an['step']}")
    sc.camera = orbit
    samples = []
    for fr in range(1, 121):
        sc.frame_set(fr)
        p = orbit.matrix_world.translation.copy()
        v = p - ctr
        az = math.degrees(math.atan2(v.x, -v.y))
        look = (-orbit.matrix_world.col[2].xyz).normalized().dot((ctr - p).normalized())
        samples.append((fr, v.length, az, look))
    dists = [s[1] for s in samples]
    check("true spherical arc (constant radius)", (max(dists) - min(dists)) / max(dists) < 0.002,
          f"r={min(dists):.4f}..{max(dists):.4f}")
    check("45 deg sweep centred on hero azimuth", abs((samples[-1][2] - samples[0][2]) - 45.0) < 0.05
          and abs((samples[-1][2] + samples[0][2]) / 2 - 35.0) < 0.05, f"{samples[0][2]:.2f}->{samples[-1][2]:.2f}")
    check("aims at subject every frame", min(s[3] for s in samples) > 0.99999)
    v_start = abs(samples[1][2] - samples[0][2])
    v_mid = abs(samples[60][2] - samples[59][2])
    check("EASE_IN_OUT (slow start, fast middle)", v_mid > 5 * v_start, f"{v_start:.4f} vs {v_mid:.4f} deg/frame")
    sc.frame_set(60)
    rot_clean = tuple(orbit.matrix_world.to_euler())
    an_h = B.animate_camera(orbit, handheld=1.0)
    noise = [(fc.data_path, m.blend_type) for fc in cb_o.fcurves for m in fc.modifiers if m.type == "NOISE"]
    check("handheld: 6 NOISE modifiers, blend_type ADD", len(noise) == 6 and all(b == "ADD" for _, b in noise))
    sc.frame_set(1)
    p1 = orbit.matrix_world.translation.copy() - ctr
    sc.frame_set(120)
    p2 = orbit.matrix_world.translation.copy() - ctr
    sweep = math.degrees(math.atan2(p2.x, -p2.y)) - math.degrees(math.atan2(p1.x, -p1.y))
    check("ADD noise keeps the orbit move", abs(sweep - 45.0) < 2.0, f"sweep={sweep:.2f}")
    sc.frame_set(60)
    check("noise perturbs rotation", max(abs(x - y) for x, y in zip(rot_clean, orbit.matrix_world.to_euler())) > 1e-5)
    keys = [{"frame": 1, "azimuth": 10, "elevation": 15, "distance": 1.5, "lens": 50},
            {"frame": 60, "azimuth": 40, "elevation": 25, "distance": 1.2},
            {"frame": 120, "azimuth": 70, "elevation": 20, "distance": 1.4, "lens": 85}]
    an_k = B.animate_camera(orbit, keys=keys)
    ok_keys = True
    detail = []
    for k in keys:
        sc.frame_set(k["frame"])
        v = orbit.matrix_world.translation - ctr
        az = math.degrees(math.atan2(v.x, -v.y))
        el = math.degrees(math.asin(v.z / v.length))
        lens_expect = k.get("lens", 50)
        good = (abs(az - k["azimuth"]) < 0.01 and abs(el - k["elevation"]) < 0.01
                and abs(v.length - k["distance"]) < 1e-4 and abs(orbit.data.lens - lens_expect) < 1e-3)
        ok_keys &= good
        detail.append(f"f{k['frame']}: az={az:.3f} el={el:.3f} d={v.length:.4f} lens={orbit.data.lens:.2f}")
    check("explicit spherical keys hit exactly", ok_keys, "; ".join(detail))
    check("re-animate is idempotent (no duplicate curves, noise cleared)",
          len(cb_o.fcurves) == 6 and len(cb_c.fcurves) == 2
          and not any(m for fc in cb_o.fcurves for m in fc.modifiers))
    B.remove_if_exists("OrbitCam", "OBJECT")
    sc.camera = cam
    sc.frame_set(1)

    print("== 8. render_hero_mask()")
    before = (sc.render.engine, sc.cycles.samples, sc.world, sc.view_settings.view_transform,
              sc.view_settings.look, sc.render.resolution_x, sc.render.resolution_y, sc.render.film_transparent,
              bpy.context.view_layer.material_override, ground.is_holdout, sc.render.use_compositing,
              sc.render.filepath, sc.camera, cd.dof.use_dof, sc.render.image_settings.color_mode)
    nmat, nworld = len(bpy.data.materials), len(bpy.data.worlds)
    mpath = os.path.join(OUT, "hero_mask.png")
    t = time.time()
    mask = B.render_hero_mask(mpath, resolution=(320, 180))
    tm = time.time() - t
    after = (sc.render.engine, sc.cycles.samples, sc.world, sc.view_settings.view_transform,
             sc.view_settings.look, sc.render.resolution_x, sc.render.resolution_y, sc.render.film_transparent,
             bpy.context.view_layer.material_override, ground.is_holdout, sc.render.use_compositing,
             sc.render.filepath, sc.camera, cd.dof.use_dof, sc.render.image_settings.color_mode)
    check("mask shape/dtype", mask.shape == (180, 320) and mask.dtype == np.float32, f"{tm:.2f}s")
    check("everything restored after mask render", before == after and len(bpy.data.materials) == nmat
          and len(bpy.data.worlds) == nworld, f"{before} vs {after}")
    mb = mask > 0.5
    rows, cols = np.where(mb.any(axis=1))[0], np.where(mb.any(axis=0))[0]
    bbox = max((cols[-1] - cols[0] + 1) / 320, (rows[-1] - rows[0] + 1) / 180)
    check("mask bbox == framed fill 0.72 (pipeline cross-check)", abs(bbox - 0.72) < 0.02, f"bbox fill={bbox:.3f}")
    check("ground excluded (holdout), hero not on border", not mb[-1, :].any() and not mb[0, :].any()
          and 5.0 < 100 * mb.mean() < 60.0, f"fill={100 * mb.mean():.1f}%")
    m_png = C.load_image_rgba_u8(mpath)
    check("mask PNG white-on-black", m_png.shape[:2] == (180, 320) and (m_png[..., 0] == 0).any() and (m_png[..., 0] == 255).any())

    print("== 9. analyze_render_image() (synthetic)")
    H, W = 180, 320
    yy, xx = np.mgrid[0:H, 0:W]
    hero_m = ((xx > 100) & (xx < 220) & (yy > 40) & (yy < 140)).astype(np.float32)

    def synth(name, bg_lo, bg_hi, hero_lo, hero_hi, extra=None):
        g = (bg_lo + (bg_hi - bg_lo) * xx / (W - 1)).astype(np.float32)
        hv = hero_lo + (hero_hi - hero_lo) * yy / (H - 1)
        g = np.where(hero_m > 0.5, hv, g)
        img = np.repeat(np.clip(np.rint(g), 0, 255).astype(np.uint8)[..., None], 3, axis=2)
        if extra is not None:
            extra(img)
        return C.save_rgba_u8_png(img, os.path.join(OUT, f"synth_{name}.png"))

    def codes(v, kind="fails"):
        return {i["code"] for i in v[kind]}

    good = B.analyze_render_image(synth("good", 30, 110, 120, 230), hero_mask=hero_m)
    check("well exposed -> ok", good["ok"] and not good["warns"], f"{codes(good)} {codes(good, 'warns')}")
    s = good["stats"]
    check("stats present", all(k in s for k in ("lum_p05", "lum_p50", "lum_p95", "linear_p50", "clipped_pct",
                                                "crushed_pct", "sat_mean", "sat_top1pct_bright", "dynamic_range",
                                                "hero_fill_pct", "hero_touches_border", "hero_p50_lum",
                                                "bg_p50_lum", "hero_bg_separation")))
    check("hero fill / separation numbers", abs(s["hero_fill_pct"] - 100 * hero_m.mean()) < 1e-2
          and s["hero_bg_separation"] > 0.2 and s["hero_touches_border"] is False)
    dark = B.analyze_render_image(synth("dark", 2, 20, 10, 30), hero_mask=hero_m)
    check("IMG_SUBJECT_DARK", "IMG_SUBJECT_DARK" in codes(dark), dark["fails"][0].get("fix", ""))
    check("truly unlit frame: FAIL IMG_SUBJECT_DARK, not the low-key WARN",
          not dark["ok"] and "IMG_LOW_KEY" not in codes(dark, "warns")
          and dark["stats"]["hero_p95_lum"] < 0.24, f"p95={dark['stats']['hero_p95_lum']}")

    def hot_strip(img):  # ~7 % of the hero blown white: p95 reads, but the body is pitch black
        img[60:72, 120:190] = 255
    pitch = B.analyze_render_image(synth("pitch", 0, 6, 0, 8, hot_strip), hero_mask=hero_m)
    check("pitch-black hero (p50 < 0.025) FAILs even when p95 reads",
          "IMG_SUBJECT_DARK" in codes(pitch) and pitch["stats"]["hero_p95_lum"] >= 0.24,
          f"p50={pitch['stats']['hero_p50_lum']} p95={pitch['stats']['hero_p95_lum']}")

    # v3.1: a glossy black sphere, rim/softbox-lit: dark body (p50 < 0.14), bright rim (p95 >= 0.28)
    rr = np.hypot((xx - 160) / 50.0, (yy - 90) / 50.0)
    sph_m = (rr < 1.0).astype(np.float32)
    sph = np.full((H, W), 14.0, np.float32)                       # dark gallery backdrop
    obs_body = 12.0 + 18.0 * np.clip(1.0 - rr, 0, 1)              # obsidian body ~0.05..0.12
    obs_rim = np.clip((rr - 0.80) / 0.20, 0, 1) * 200.0           # bright rim ring (outer 20 %)
    obs_cap = np.where(np.hypot((xx - 140) / 14.0, (yy - 68) / 8.0) < 1.0, 230.0, 0.0)  # small spec cap
    sph = np.where(sph_m > 0.5, np.maximum(obs_body + obs_rim, obs_cap), sph)
    sph_img = np.repeat(np.clip(np.rint(sph), 0, 255).astype(np.uint8)[..., None], 3, axis=2)
    sph_path = C.save_rgba_u8_png(sph_img, os.path.join(OUT, "synth_lowkey_sphere.png"))
    lowkey = B.analyze_render_image(sph_path, hero_mask=sph_m)
    ls = lowkey["stats"]
    check("low-key glossy sphere: p50 < 0.14, p95 >= 0.28 (fixture)",
          ls["hero_p50_lum"] < 0.14 and ls["hero_p95_lum"] >= 0.28, f"p50={ls['hero_p50_lum']} p95={ls['hero_p95_lum']}")
    check("low-key glossy sphere -> WARN IMG_LOW_KEY, 0 FAIL (deliverable)",
          lowkey["ok"] and not lowkey["fails"] and "IMG_LOW_KEY" in codes(lowkey, "warns"),
          f"fails={codes(lowkey)} warns={codes(lowkey, 'warns')}")
    lk = next((w for w in lowkey["warns"] if w["code"] == "IMG_LOW_KEY"), {})
    check("IMG_LOW_KEY message / fix wording",
          lk.get("message", "").startswith("HERO low-key (p50 ") and "p95 " in lk.get("message", "")
          and lk.get("fix") == "OK if intentionally dark/moody; otherwise lift key light slightly", lk.get("message", ""))
    check("subject_p95_lum recorded", "subject_p95_lum" in ls and abs(ls["subject_p95_lum"] - ls["hero_p95_lum"]) < 1e-9)
    bright = B.analyze_render_image(synth("bright", 150, 200, 225, 250), hero_mask=hero_m)
    check("IMG_SUBJECT_BRIGHT", "IMG_SUBJECT_BRIGHT" in codes(bright))

    def blow(img):
        img[:60, :] = 255
    clip_v = B.analyze_render_image(synth("clipped", 30, 110, 120, 230, blow), hero_mask=hero_m)
    check("IMG_HIGHLIGHTS_CLIPPED", "IMG_HIGHLIGHTS_CLIPPED" in codes(clip_v), f"{clip_v['stats']['clipped_pct']}%")
    edge_m = hero_m.copy()
    edge_m[60:100, 0:110] = 1.0
    crop = B.analyze_render_image(os.path.join(OUT, "synth_good.png"), hero_mask=edge_m)
    check("IMG_HERO_CROPPED", "IMG_HERO_CROPPED" in codes(crop))
    crop_ok = B.analyze_render_image(os.path.join(OUT, "synth_good.png"), hero_mask=edge_m, allow_edge_touch=True)
    check("allow_edge_touch suppresses crop", "IMG_HERO_CROPPED" not in codes(crop_ok))
    tiny = np.zeros((H, W), np.float32)
    tiny[85:95, 155:165] = 1.0
    small = B.analyze_render_image(os.path.join(OUT, "synth_good.png"), hero_mask=tiny)
    check("IMG_HERO_TOO_SMALL", "IMG_HERO_TOO_SMALL" in codes(small))
    flat = B.analyze_render_image(synth("flat", 40, 200, 80, 160), hero_mask=hero_m)
    check("IMG_FLAT_SILHOUETTE", "IMG_FLAT_SILHOUETTE" in codes(flat, "warns"),
          f"sep={flat['stats']['hero_bg_separation']}")
    low = B.analyze_render_image(synth("lowc", 95, 110, 100, 115))
    check("IMG_LOW_CONTRAST (no mask)", "IMG_LOW_CONTRAST" in codes(low) | codes(low, "warns"))
    by_path = B.analyze_render_image(os.path.join(OUT, "synth_good.png"), hero_mask=mpath)
    check("hero_mask accepts a mask PNG path (resized)", "hero_fill_pct" in by_path["stats"])

    def emissive(img):
        img[10:30, 10:40] = (255, 40, 10)   # 1.0 % of the frame: a blown red LED strip
        img[30:50, 10:40] = (250, 60, 0)
    emi = B.analyze_render_image(synth("emissive", 30, 110, 120, 200, emissive), hero_mask=hero_m)
    check("blown saturated emissive -> IMG_SATURATED_HIGHLIGHTS", "IMG_SATURATED_HIGHLIGHTS" in codes(emi, "warns"),
          f"top1%={emi['stats']['sat_top1pct_bright']}")

    print("== 10. render() (clay + aspect)")
    r_beauty = B.render(os.path.join(OUT, "beauty.png"), quality="draft", resolution=(480, 270), samples=8)
    r_clay = B.render(os.path.join(OUT, "clay.png"), quality="draft", clay=True, resolution=(480, 270), samples=8)
    img_c = C.load_image_rgba_u8(r_clay["path"])
    check("clay render written", img_c.shape == (270, 480, 4) and img_c[..., :3].std() > 3,
          f"{r_clay['time_s']}s {r_clay['device']}/{r_clay['backend']}")
    check("clay override restored + material removed", bpy.context.view_layer.material_override is None
          and "_BlenduhClay" not in bpy.data.materials and sc.camera == cam)
    check("render result dict", all(k in r_clay for k in ("path", "time_s", "analysis", "mask_path", "engine"))
          and r_clay["time_s"] > 0 and r_clay["analysis"]["stats"].get("hero_fill_pct", 0) > 5)
    sat_b = r_beauty["analysis"]["stats"]["sat_mean"]
    sat_c = r_clay["analysis"]["stats"]["sat_mean"]
    check("clay is neutral (less saturated than beauty)", sat_c < sat_b, f"{sat_c} < {sat_b}")
    check("framed hero not cropped in beauty render", "IMG_HERO_CROPPED" not in codes(r_beauty["analysis"])
          and abs(r_beauty["analysis"]["stats"]["hero_bbox_fill"] - 0.72) < 0.02,
          f"bbox={r_beauty['analysis']['stats']['hero_bbox_fill']}")
    set_res(1080, 1920)
    r_port = B.render(os.path.join(OUT, "portrait.png"), quality="draft", samples=4, analyze=False)
    check("quality tier keeps portrait aspect", tuple(r_port["resolution"]) == (360, 640), str(r_port["resolution"]))
    set_res(960, 540)
    B.frame(cam)

    print("== 11. review() end-to-end")
    rdir = os.path.join(OUT, "review")
    buf = io.StringIO()
    t = time.time()
    with contextlib.redirect_stdout(buf):
        rep = B.review(rdir, quality="draft")
    tr = time.time() - t
    stdout = buf.getvalue()
    print("    --- review() stdout ---")
    for line in stdout.rstrip().splitlines():
        print("    | " + line)
    with open(os.path.join(rdir, "report.json"), encoding="utf-8") as fh:
        report = json.load(fh)
    token = report["token"]
    check("report.json token / accepted / defects", len(token) == 3 and all(c in C.TOKEN_ALPHABET for c in token)
          and report["accepted"] is False and report["defects"] == [], f"{tr:.1f}s")
    check("report verdict + sheet_path", set(report["verdict"]) >= {"ok", "fails", "warns", "stats"}
          and os.path.isfile(report["sheet_path"]) and report["sheet_path"].endswith("sheet.png"))
    check("token NOT leaked to stdout", token_free(stdout, token))
    check("token NOT in returned dict", rep["token"] != token and token not in json.dumps(rep["verdict"]))
    lines = stdout.rstrip().splitlines()
    check("verdict block <= 15 lines", lines and lines[0].startswith("BLENDUH REVIEW") and len(lines) <= 15,
          f"{len(lines)} lines")
    for k in ("hero", "clay", "detail", "overview"):
        p = os.path.join(rdir, f"{k}.png")
        im = C.load_image_rgba_u8(p) if os.path.isfile(p) else None
        check(f"panel {k}.png non-blank", im is not None and im[..., :3].std() > 2,
              f"std={im[..., :3].std():.1f}" if im is not None else "missing")
    sheet = C.load_image_rgba_u8(report["sheet_path"])
    sh, sw = sheet.shape[:2]
    check("sheet.png valid dims + non-blank", sw >= 600 and sh >= 360 and sheet[..., :3].std() > 10,
          f"{sw}x{sh} std={sheet[..., :3].std():.1f}")
    check("sheet dims recorded", tuple(report["sheet_size"]) == (sw, sh))
    burned = None
    for s_ in range(2, 10):
        cp = sheet.copy()
        C._draw_token(cp, token, s_)
        if np.array_equal(cp, sheet):
            other = next(t_ for t_ in ("ZZZ", "XYW", "AAA") if t_ != token)
            cp2 = sheet.copy()
            C._draw_token(cp2, other, s_)
            if not np.array_equal(cp2, sheet):
                burned = s_
                break
    check("view token burned into sheet pixels", burned is not None, f"scale={burned}")
    hero_stats = report["verdict"]["stats"].get("image", {})
    check("image audit merged (hero mask metrics)", "hero_fill_pct" in hero_stats and "hero_bg_separation" in hero_stats)
    sib = {"geometry": "geometry", "materials": "materials", "lighting": "materials"}
    exp_ok = all((s in report["audits"]["ran"]) if importlib.util.find_spec(f"blenduh.{m}") else
                 (s in report["audits"]["skipped"]) for s, m in sib.items())
    check("sibling audits lazily ran-or-skipped", exp_ok, json.dumps(report["audits"]))
    check("audit cameras cleaned + scene restored", sc.camera == cam and not any(
        o.name.startswith("BlenduhAudit") for o in bpy.data.objects) and bpy.context.view_layer.material_override is None
        and not any(c.name.startswith("BlenduhAudit") for c in bpy.data.cameras))
    pf = report["panel_framing"]
    check("detail = 100 mm close-up, overview = 55 deg elevated",
          abs(pf["detail"]["lens_mm"] - 100) < 1e-6 and abs(pf["overview"]["elevation_deg"] - 55.0) < 1e-6
          and pf["detail"]["distance"] < info["distance"])

    print("== 12. deliver()")
    ddir = os.path.join(OUT, "deliver")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        drep = B.deliver(ddir, quality="draft", save_blend=True)
    dout = buf.getvalue()
    for line in dout.rstrip().splitlines():
        print("    | " + line)
    fin = C.load_image_rgba_u8(os.path.join(ddir, "final.png"))
    check("final.png rendered", fin.shape[:2] == (360, 640) and fin[..., :3].std() > 3)
    check("scene.blend saved as copy", os.path.isfile(os.path.join(ddir, "scene.blend")) and bpy.data.filepath == "")
    with open(os.path.join(ddir, "deliver_report.json"), encoding="utf-8") as fh:
        dr = json.load(fh)
    check("deliver_report.json", dr["kind"] == "deliver" and "verdict" in dr and dr["final_path"].endswith("final.png"))
    dl = dout.rstrip().splitlines()  # Blender's own "Info: Saved copy" operator report may precede
    blk = dl[next((i for i, ln in enumerate(dl) if ln.startswith("BLENDUH DELIVER")), len(dl)):]
    check("deliver block <= 15 lines", blk and len(blk) <= 15, f"{len(blk)} lines")

    # ------------------------------------------------------------------ v1.1 regressions
    print("== 13. v1.1: volume-only objects excluded from CLAY renders and render_hero_mask()")
    MRES = (320, 180)

    def mean_diff(p, q):
        a_, b_ = C.load_image_rgba_u8(p), C.load_image_rgba_u8(q)
        return float(np.abs(a_[..., :3].astype(np.float64) - b_[..., :3].astype(np.float64)).mean())

    m_ref = B.render_hero_mask(os.path.join(OUT, "v11_mask_ref.png"), targets=HERO, camera=cam, resolution=MRES)
    c_ref = B.render(os.path.join(OUT, "v11_clay_ref.png"), quality="draft", clay=True, resolution=MRES,
                     samples=8, analyze=False)
    # A mist cube enclosing the product (in HERO on purpose: the worst case), a camera-facing smoke
    # card tagged blenduh_volume, and a bare VOLUME object.
    mist = mesh_obj("MistCube", box(1.6, 1.6, 0.8, z0=-0.05), "HERO")
    vm = bpy.data.materials.new("MistVolume")
    vt = C.ensure_material_nodes(vm)
    vt.nodes.clear()
    v_out = vt.nodes.new("ShaderNodeOutputMaterial")
    pv = vt.nodes.new("ShaderNodeVolumePrincipled")
    pv.inputs["Density"].default_value = 0.6
    vt.links.new(pv.outputs["Volume"], v_out.inputs["Volume"])
    mist.data.materials.append(vm)
    card = mesh_obj("SmokeCard", box(0.5, 0.01, 0.4), "SET")
    card.location.y = -0.25
    card.data.materials.append(material("SmokeCardMat", "#b0b0b0", 0.5))
    card["blenduh_volume"] = True
    fog = bpy.data.objects.new("FogVDB", bpy.data.volumes.new("FogVDB"))
    bpy.data.collections["SET"].objects.link(fog)
    vol_names = ["FogVDB", "MistCube", "SmokeCard"]
    check("_is_volume_only: volume-material mesh, tagged mesh, VOLUME object; never surface meshes",
          CAM._is_volume_only(mist) and CAM._is_volume_only(card) and CAM._is_volume_only(fog)
          and not any(CAM._is_volume_only(o) for o in (body, knob, ground)))

    m_vol = B.render_hero_mask(os.path.join(OUT, "v11_mask_vol.png"), camera=cam, resolution=MRES)
    check("hero mask (targets=None -> HERO incl. mist) == mask without volumes",
          m_ref.mean() > 0.03 and abs(float(m_vol.mean()) - float(m_ref.mean())) < 0.005,
          f"fill ref {m_ref.mean():.4f} vs with volumes {m_vol.mean():.4f}")
    m_hero = B.render_hero_mask(os.path.join(OUT, "v11_mask_hero.png"), targets=HERO, camera=cam, resolution=MRES)
    check("hero mask (explicit hero) not zeroed by a holdout mist cube",
          abs(float(m_hero.mean()) - float(m_ref.mean())) < 0.005, f"{m_hero.mean():.4f}")
    check("mask: hide_render restored", not any(bpy.data.objects[n].hide_render for n in vol_names))
    c_vol = B.render(os.path.join(OUT, "v11_clay_vol.png"), quality="draft", clay=True, resolution=MRES,
                     samples=8, analyze=False)
    d_clay = mean_diff(c_ref["path"], c_vol["path"])
    check("clay render hides all 3 volume-only objects (no opaque clay blocks)",
          sorted(c_vol["clay_hidden_volumes"]) == vol_names and d_clay < 2.0,
          f"hidden={c_vol['clay_hidden_volumes']} mean |diff| vs no-volume clay {d_clay:.2f}/255")
    check("clay: hide_render + override restored", not any(bpy.data.objects[n].hide_render for n in vol_names)
          and bpy.context.view_layer.material_override is None)
    # Negative controls: with the exclusion disabled the same scene corrupts both renders (v1 bug).
    _orig_hide = CAM._hide_volume_only
    CAM._hide_volume_only = lambda saved, scene: []
    try:
        m_bad = B.render_hero_mask(os.path.join(OUT, "v11_mask_v1bug.png"), targets=HERO, camera=cam, resolution=MRES)
        c_bad = B.render(os.path.join(OUT, "v11_clay_v1bug.png"), quality="draft", clay=True, resolution=MRES,
                         samples=8, analyze=False)
    finally:
        CAM._hide_volume_only = _orig_hide
    d_bad = mean_diff(c_ref["path"], c_bad["path"])
    check("control: without the fix the mist cube zeroes the hero mask",
          float(m_bad.mean()) < 0.5 * float(m_ref.mean()), f"{m_bad.mean():.4f} vs {m_ref.mean():.4f}")
    check("control: without the fix clay shows grey/black volume blocks", d_bad > 10.0 * max(d_clay, 0.5),
          f"mean |diff| {d_bad:.2f}/255")
    rr = B.review(os.path.join(OUT, "v11_review"), targets=HERO, quality="draft")
    clay_panel = C.load_image_rgba_u8(os.path.join(OUT, "v11_review", "clay.png"))
    hero_fill = rr["verdict"]["stats"]["image"].get("hero_fill_pct", 0.0)
    check("review(): CLAY panel + hero mask see through the volumes", clay_panel[..., :3].std() > 3
          and hero_fill > 3.0 and not any(bpy.data.objects[n].hide_render for n in vol_names),
          f"hero_fill_pct={hero_fill} clay std={clay_panel[..., :3].std():.1f}")
    for n in vol_names:
        ob = bpy.data.objects[n]
        data = ob.data
        bpy.data.objects.remove(ob, do_unlink=True)
        if isinstance(data, bpy.types.Volume):
            bpy.data.volumes.remove(data)

    print("== 14. v1.1: smart UV gating (object-space procedural parts never FAIL on UVs)")
    check("test meshes carry no UV map (worst case)", len(body.data.uv_layers) == 0 and len(knob.data.uv_layers) == 0)
    B.material(knob, "anodized_aluminum")                        # object-space knurled knob
    B.material(body, "glazed_ceramic", pattern="uv_dot_grid")     # samples UV coordinates
    tagged = mesh_obj("Bracket", box(0.05, 0.05, 0.05, z0=0.0), "HERO")
    tagged.location.x = -0.12
    B.material(tagged, "concrete")
    probe_img = bpy.data.materials.new("ImgProbe")
    pt = C.ensure_material_nodes(probe_img)
    pt.nodes.new("ShaderNodeTexImage")
    check("samples_uv: uv_dot_grid / unlinked Image Texture yes; object-space presets no",
          CAM.samples_uv(body) and not CAM.samples_uv(knob) and not CAM.samples_uv(tagged)
          and CAM._tree_samples_uv(probe_img.node_tree))
    tagged["blenduh_require_uv"] = True
    check("samples_uv: obj['blenduh_require_uv'] forces the gate", CAM.samples_uv(tagged))
    del tagged["blenduh_require_uv"]
    heroes3 = [body, knob, tagged]

    def uv_fail_objs(verdict):
        return sorted({f["object"] for f in verdict["fails"] if f.get("section") == "uv"})

    v_off, info_off = CAM._run_audits(sc, heroes3, C.make_verdict(), include_uv=False)
    check("include_uv=False: only the UV-sampled hero is gated",
          info_off["uv_audited"] == ["Body"] and sorted(info_off["uv_skipped_object_space"]) == ["Bracket", "Knob"]
          and uv_fail_objs(v_off) == ["Body"], f"{info_off['uv_audited']} fails={uv_fail_objs(v_off)}")
    v_on, info_on = CAM._run_audits(sc, heroes3, C.make_verdict(), include_uv=True)
    check("include_uv=True: every hero mesh is audited",
          sorted(info_on["uv_audited"]) == ["Body", "Bracket", "Knob"]
          and uv_fail_objs(v_on) == ["Body", "Bracket", "Knob"], str(uv_fail_objs(v_on)))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        d2 = B.deliver(os.path.join(OUT, "v11_deliver"), targets=heroes3, quality="draft", save_blend=False)
    d2_uv = uv_fail_objs(d2["verdict"])
    check("deliver(): UV-sampled mesh gated, object-space knob/bracket skipped cleanly",
          d2_uv == ["Body"] and sorted(d2["audits"]["uv_skipped_object_space"]) == ["Bracket", "Knob"],
          f"uv fails={d2_uv} skipped={d2['audits']['uv_skipped_object_space']}")
    check("deliver() signature: include_uv=False default",
          inspect.signature(B.deliver).parameters["include_uv"].default is False)

    print("== 15. v2.0: deliver(samples=, resolution=) recorded; MP4 inherits engine + samples")
    dsig = inspect.signature(B.deliver).parameters
    check("deliver() signature: samples=None, resolution=None",
          dsig["samples"].default is None and dsig["resolution"].default is None)
    f_range = (sc.frame_start, sc.frame_end)
    sc.frame_start, sc.frame_end = 1, 3
    sdir = os.path.join(OUT, "v2_deliver_samples")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        d3 = B.deliver(sdir, targets=heroes3, quality="draft", save_blend=False, samples=32,
                       resolution=(320, 180), render_mp4=True)
    sc.frame_start, sc.frame_end = f_range
    with open(os.path.join(sdir, "deliver_report.json"), encoding="utf-8") as fh:
        dr3 = json.load(fh)
    check("deliver(samples=32): deliver_report.json records samples == 32",
          dr3["render"]["samples"] == 32 and dr3["requested"]["samples"] == 32 and d3["render"]["samples"] == 32,
          f"{dr3['render']} {dr3['requested']}")
    check("deliver(resolution=(320, 180)): effective resolution recorded + final.png size",
          list(dr3["render"]["resolution"]) == [320, 180] and list(dr3["requested"]["resolution"]) == [320, 180]
          and C.load_image_rgba_u8(os.path.join(sdir, "final.png")).shape[:2] == (180, 320),
          f"{dr3['render']['resolution']}")
    mp4 = dr3.get("mp4") or {}
    check("deliver(render_mp4=True, samples=32): MP4 written with scene engine + 32 samples",
          dr3["mp4_path"] and os.path.isfile(dr3["mp4_path"]) and mp4.get("samples") == 32
          and mp4.get("engine") == dr3["render"]["engine"] and mp4.get("frame_count") == 3,
          f"mp4={mp4} warns={[w['code'] for w in dr3['verdict']['warns']]}")
    check("deliver(): no stale MP4 error warning",
          not any(w["code"].startswith("DELIVER_") for w in dr3["verdict"]["warns"]))
    check("render settings restored after MP4 (still output, range)",
          sc.render.image_settings.media_type == "IMAGE" and sc.render.image_settings.file_format == "PNG"
          and (sc.frame_start, sc.frame_end) == f_range)

    # ------------------------------------------------------------------ v3.0
    print("== 16. v3.0: IMG_HERO_SMALL (synthetic masks) + frame(fill=)")
    H2, W2 = 180, 320
    yy2, xx2 = np.mgrid[0:H2, 0:W2]

    def disc_mask(diam_frac_h, cx=160.0, cy=90.0):
        rr_ = diam_frac_h * H2 / 2.0
        return (((xx2 - cx) ** 2 + (yy2 - cy) ** 2) <= rr_ * rr_).astype(np.float32)

    def all_codes(v):
        return {i["code"] for i in v["fails"]} | {i["code"] for i in v["warns"]}

    simg = os.path.join(OUT, "synth_good.png")
    v_tiny = B.analyze_render_image(simg, hero_mask=disc_mask(0.26), hero_max_dim=0.3)
    st_ = v_tiny["stats"]
    hs_fail = next((f for f in v_tiny["fails"] if f["code"] == "IMG_HERO_SMALL"), None)
    check("tiny studio hero (26% h) -> IMG_HERO_SMALL FAIL with the literal fix",
          hs_fail is not None and hs_fail["fix"] == "hero fills only 26%h/15%w -> tighten "
          "B.frame(cam, B.hero(), fill=0.68) or increase lens_mm",
          hs_fail["fix"] if hs_fail else str(all_codes(v_tiny)))
    check("hero_frac / hero_height_frac / hero_width_frac stats",
          abs(st_["hero_height_frac"] - 0.2611) < 0.01 and abs(st_["hero_width_frac"] - 0.1469) < 0.01
          and 0.025 < st_["hero_frac"] < 0.035 and st_["hero_max_dim_m"] == 0.3, str(st_))
    check("IMG_HERO_SMALL replaces (does not duplicate) the soft IMG_HERO_TOO_SMALL band",
          "IMG_HERO_TOO_SMALL" not in all_codes(v_tiny))
    v_warn = B.analyze_render_image(simg, hero_mask=disc_mask(0.34))
    check("34% h hero -> IMG_HERO_SMALL WARN (not FAIL)",
          "IMG_HERO_SMALL" in {w["code"] for w in v_warn["warns"]}
          and "IMG_HERO_SMALL" not in {f["code"] for f in v_warn["fails"]}, str(all_codes(v_warn)))
    v_ok = B.analyze_render_image(simg, hero_mask=disc_mask(0.46), hero_max_dim=0.3)
    check("properly framed small studio hero (46% h) -> no IMG_HERO_SMALL", "IMG_HERO_SMALL" not in all_codes(v_ok))
    bar = ((xx2 > 80) & (xx2 < 240) & (yy2 > 84) & (yy2 < 96)).astype(np.float32)
    v_bar = B.analyze_render_image(simg, hero_mask=bar, hero_max_dim=0.5)
    check("long thin hero spanning 50% w -> no IMG_HERO_SMALL", "IMG_HERO_SMALL" not in all_codes(v_bar))
    v_arch = B.analyze_render_image(simg, hero_mask=disc_mask(0.26), hero_max_dim=12.0)
    check("architecture-scale hero (12 m) exempt; legacy IMG_HERO_TOO_SMALL warn kept",
          "IMG_HERO_SMALL" not in all_codes(v_arch)
          and "IMG_HERO_TOO_SMALL" in {w["code"] for w in v_arch["warns"]}, str(all_codes(v_arch)))
    v_edge = B.analyze_render_image(simg, hero_mask=disc_mask(0.26, cx=8.0), allow_edge_touch=True)
    check("edge-touching hero (environment framing) exempt", "IMG_HERO_SMALL" not in all_codes(v_edge))
    check("frame(fill=) alias of fill_ratio", "fill" in inspect.signature(B.frame).parameters
          and inspect.signature(B.frame).parameters["fill_ratio"].default == 0.72)

    print("== 17. v3.0: live IMG_HERO_SMALL (tiny sphere vs framed hero vs architecture)")
    B.new_scene(engine="CYCLES", seed=7)
    sc = bpy.context.scene
    set_res(1920, 1080)

    def uv_sphere(r, z0=0.0):
        def build(bm):
            bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=24, radius=r)
            for v in bm.verts:
                v.co.z += z0 + r
        return build

    orb = mesh_obj("Obsidian", uv_sphere(0.12), "HERO")
    for p_ in orb.data.polygons:
        p_.use_smooth = True
    orb.data.materials.append(material("ObsidianMat", "#5b4b6e", 0.2))
    ground = mesh_obj("Ground", box(30.0, 30.0, 0.0001, z0=-0.0001), "SET")
    ground["blenduh_role"] = "backdrop"
    ground.data.materials.append(material("GroundMat", "#55575c", 0.8))
    area_light("Key", (0.9, -0.9, 1.0), (0, 0, 0.1), 60.0, 0.8)
    area_light("Fill", (-1.0, -0.6, 0.5), (0, 0, 0.1), 15.0, 1.2)
    cam = B.camera()
    fr_small = B.frame(cam, fill_ratio=0.26)
    r_small = B.render(os.path.join(OUT, "v3_orb_small.png"), quality="draft", resolution=(480, 270), samples=8)
    a_small = r_small["analysis"]
    check("live: obsidian orb at 26% frame -> IMG_HERO_SMALL FAIL",
          "IMG_HERO_SMALL" in {f["code"] for f in a_small["fails"]}
          and abs(a_small["stats"]["hero_max_dim_m"] - 0.24) < 0.01,
          f"h={a_small['stats']['hero_height_frac']} w={a_small['stats']['hero_width_frac']} "
          f"frac={a_small['stats']['hero_frac']} codes={all_codes(a_small)}")
    fr_ok = B.frame(cam, B.hero(), fill=0.68)  # the literal fix
    r_ok = B.render(os.path.join(OUT, "v3_orb_framed.png"), quality="draft", resolution=(480, 270), samples=8)
    check("live: applying the fix (fill=0.68) clears IMG_HERO_SMALL",
          abs(fr_ok["fill_y"] - 0.68) < 0.01 and "IMG_HERO_SMALL" not in all_codes(r_ok["analysis"])
          and "IMG_HERO_TOO_SMALL" not in all_codes(r_ok["analysis"]),
          f"fill_y={fr_ok['fill_y']:.3f} h={r_ok['analysis']['stats']['hero_height_frac']}")
    bpy.data.objects.remove(orb, do_unlink=True)
    bld = mesh_obj("Building", box(12.0, 8.0, 6.0), "HERO")
    bld.data.materials.append(material("Concrete", "#9a958c", 0.7))
    B.frame(cam, fill_ratio=0.30, elevation_deg=12.0)
    r_arch = B.render(os.path.join(OUT, "v3_building.png"), quality="draft", resolution=(480, 270), samples=8)
    check("live: 12 m building exterior framed at 30% -> no IMG_HERO_SMALL false positive",
          "IMG_HERO_SMALL" not in all_codes(r_arch["analysis"])
          and r_arch["analysis"]["stats"]["hero_max_dim_m"] >= 12.0 - 1e-3,
          f"{all_codes(r_arch['analysis'])} span={r_arch['analysis']['stats']['hero_bbox_fill']}")
    bpy.data.objects.remove(bld, do_unlink=True)

    print("== 18. v3.0: decal-aware DETAIL 100% crop + asymmetric draft review sheet")
    panel = mesh_obj("Panel", box(0.40, 0.28, 0.03), "HERO")
    panel.data.materials.append(material("PanelMat", "#24272d", 0.4))
    pknob = mesh_obj("PanelKnob", cylinder(0.04, 0.05, z0=0.03), "HERO")
    pknob.location = (0.10, -0.02, 0.0)
    pknob.data.materials.append(material("PKnobMat", "#c9c9c9", 0.3))
    legend = (B.decal_canvas(640, 240, bg=None)
              .text(0.5, 0.42, "CUTOFF", scale=9, align="center", valign="middle", color="#f2f3f5")
              .rect(0.1, 0.8, 0.8, 0.06, fill="#ff6a1a"))
    REG = (-0.195, -0.075, 0.06, 0.13)  # back-left (upper-left on screen) corner of the panel
    B.apply_decal(panel, legend, region=REG)
    under = mesh_obj("UnderTag", box(0.05, 0.05, 0.01), "SET")
    under.location = (0.6, 0.6, 0.0)
    under.data.materials.append(material("UnderMat", "#444444", 0.5))
    B.apply_decal(under, legend, side="-Z")
    cam = B.camera()
    B.frame(cam, [panel, pknob])
    regs = json.loads(panel["blenduh_decal_regions"])
    mw = np.array(panel.matrix_world)
    ink_w = np.asarray(regs[0]["ink_corners"]) @ mw[:3, :3].T + mw[:3, 3]
    q_ = ndc(cam, [Vector(p) for p in ink_w])
    ink_ctr = ((q_[:, 0].min() + q_[:, 0].max()) / 2, (q_[:, 1].min() + q_[:, 1].max()) / 2)
    check("decal sits off-centre (upper-left) in the hero frame", ink_ctr[0] < 0.45 and ink_ctr[1] > 0.6,
          f"ndc centre {ink_ctr[0]:.3f},{ink_ctr[1]:.3f}")
    check("facing-away (-Z) decal is never a DETAIL candidate",
          CAM._decal_candidates(sc, cam, [under]) == [] and len(CAM._decal_candidates(sc, cam, [panel])) == 1)
    tp_, tname_ = CAM._explicit_detail_points((0.1, -0.02, 0.08), CAM._collect_points([panel, pknob]))
    check("detail_target=(x, y, z) -> a small box around the point",
          tname_ == "point" and tp_.shape == (8, 3) and np.allclose(tp_.mean(axis=0), (0.1, -0.02, 0.08))
          and CAM._ndc_box(sc, cam, tp_) is not None)

    rdir3 = os.path.join(OUT, "v3_review_decal")
    buf = io.StringIO()
    t = time.time()
    with contextlib.redirect_stdout(buf):
        B.review(rdir3, quality="draft")
    tr3 = time.time() - t
    with open(os.path.join(rdir3, "report.json"), encoding="utf-8") as fh:
        rep3 = json.load(fh)
    dt3 = rep3["detail_target"]
    check("review(): DETAIL auto-targets the decal", dt3["kind"] == "decal" and dt3["object"] == "Panel"
          and dt3["decal"] == "Panel_Decal" and dt3["face"] == "+Z"
          and rep3["panel_framing"]["detail"]["mode"] == "crop",
          json.dumps({k: v for k, v in dt3.items() if k != "candidates"}))
    hc = dt3["hero_ndc_center"]
    check("DETAIL crop centred on the decal ink in the hero frame, zoomed >= 2.5x",
          abs(hc[0] - ink_ctr[0]) < 0.01 and abs(hc[1] - ink_ctr[1]) < 0.01 and dt3["zoom"] >= 2.5,
          f"crop {hc[0]:.3f},{hc[1]:.3f} vs ink {ink_ctr[0]:.3f},{ink_ctr[1]:.3f} zoom {dt3['zoom']:.2f}")
    hero3 = C.load_image_rgba_u8(os.path.join(rdir3, "hero.png"))
    det3 = C.load_image_rgba_u8(os.path.join(rdir3, "detail.png"))
    Hh, Hw = hero3.shape[:2]
    z3 = dt3["zoom"]
    cw, ch = int(round(Hw / z3)), int(round(Hh / z3))
    x0 = int(round((hc[0] - 0.5 / z3) * Hw))
    y0 = int(round((1.0 - hc[1] - 0.5 / z3) * Hh))
    hero_win = hero3[y0:y0 + ch, x0:x0 + cw, :3].astype(np.float64)
    det_small = C.resize_rgba_u8(det3, cw, ch)[..., :3].astype(np.float64)
    crop_err = float(np.abs(hero_win - det_small).mean())
    check("DETAIL is an exact zoomed crop of HERO (same viewpoint: same glare / occluders)",
          det3.shape[:2] == hero3.shape[:2] and crop_err < 6.0, f"mean |diff| {crop_err:.2f}/255 window {cw}x{ch}")
    def orange(im):  # the legend's #ff6a1a underline ink
        f_ = im[..., :3].astype(np.float64) / 255.0
        return (f_[..., 0] > 0.5) & (f_[..., 0] - f_[..., 1] > 0.2) & (f_[..., 0] - f_[..., 2] > 0.3)
    o_det, o_hero = orange(det3), orange(hero3)
    iy, ix = np.nonzero(o_det)
    check("DETAIL zooms onto the legend: its ink is magnified ~zoom^2 and centred",
          o_det.mean() > 0.01 and o_det.mean() > 10 * o_hero.mean()
          and abs(ix.mean() / Hw - 0.5) < 0.25 and abs(iy.mean() / Hh - 0.5) < 0.25,
          f"orange ink {100 * o_det.mean():.2f}% vs hero {100 * o_hero.mean():.3f}% "
          f"centroid {ix.mean() / Hw:.2f},{iy.mean() / Hh:.2f}" if iy.size else "no ink")
    check("framed studio hero in live review: no IMG_HERO_SMALL false positive",
          "IMG_HERO_SMALL" not in all_codes(rep3["verdict"]))

    pr = rep3["panel_render"]
    check("asymmetric draft: HERO + DETAIL full tier (640x360, 24 spp)",
          pr["hero"] == {"resolution": [640, 360], "samples": 24, "denoise": True}
          and pr["detail"] == {"resolution": [640, 360], "samples": 24, "denoise": True}, json.dumps(pr))
    check("asymmetric draft: CLAY + OVERVIEW at 50% res, no denoiser, same total sample budget",
          rep3["draft_fast_panels"] == ["clay", "overview"]
          and pr["clay"] == {"resolution": [320, 180], "samples": 96, "denoise": False}
          and pr["overview"] == {"resolution": [320, 180], "samples": 96, "denoise": False}
          and sc.cycles.use_denoising is True
          and C.load_image_rgba_u8(os.path.join(rdir3, "clay.png")).shape[:2] == (180, 320))
    check("scene resolution restored to the hero tier after review",
          (sc.render.resolution_x, sc.render.resolution_y) == (640, 360))
    sheet3 = C.load_image_rgba_u8(rep3["sheet_path"])
    check("draft sheet: valid dims, recorded, hero-height layout",
          tuple(rep3["sheet_size"]) == (sheet3.shape[1], sheet3.shape[0])
          and sheet3.shape[1] == 4 + 640 + 4 + 208 + 4 and sheet3.shape[0] > 368, f"{sheet3.shape}")
    g = C._GUTTER
    check("no double-AgX: sheet HERO quadrant == hero.png bytes",
          np.array_equal(sheet3[g + 180:g + 360, g:g + 640], hero3[180:360]))
    clay_up = C.resize_rgba_u8(C.load_image_rgba_u8(os.path.join(rdir3, "clay.png")), 640, 360)
    want_clay = C.fit_rgba_u8(clay_up, 208, 117)
    xs3 = g + 640 + g
    check("CLAY quadrant == upscaled clay.png fitted (no re-transform, no sizing drift)",
          np.array_equal(sheet3[g + 40:g + 117, xs3:xs3 + 208], want_clay[40:117]))
    burned3 = None
    for s_ in range(2, 10):
        cp = sheet3.copy()
        C._draw_token(cp, rep3["token"], s_)
        if np.array_equal(cp, sheet3):
            cp2 = sheet3.copy()
            C._draw_token(cp2, next(t_ for t_ in ("ZZZ", "XYW", "AAA") if t_ != rep3["token"]), s_)
            if not np.array_equal(cp2, sheet3):
                burned3 = s_
                break
    check("unambiguous 3-char token burned into the draft sheet",
          len(rep3["token"]) == 3 and all(c in C.TOKEN_ALPHABET for c in rep3["token"]) and burned3 is not None)
    rt = rep3["render_times_s"]
    print(f"    draft review {tr3:.1f}s  render times {rt}")

    rdir4 = os.path.join(OUT, "v3_review_knob")
    with contextlib.redirect_stdout(io.StringIO()):
        B.review(rdir4, quality="draft", detail_target=pknob)
    with open(os.path.join(rdir4, "report.json"), encoding="utf-8") as fh:
        rep4 = json.load(fh)
    pk = CAM._collect_points([pknob])
    q4 = ndc(cam, [Vector(p) for p in pk])
    k_ctr = ((q4[:, 0].min() + q4[:, 0].max()) / 2, (q4[:, 1].min() + q4[:, 1].max()) / 2)
    check("detail_target=obj override beats the decal", rep4["detail_target"]["kind"] == "explicit"
          and rep4["detail_target"]["target"] == "PanelKnob"
          and abs(rep4["detail_target"]["hero_ndc_center"][0] - k_ctr[0]) < 0.01
          and abs(rep4["detail_target"]["hero_ndc_center"][1] - k_ctr[1]) < 0.01,
          json.dumps(rep4["detail_target"].get("hero_ndc_center")))
    check("review() signature: detail_target=None",
          inspect.signature(B.review).parameters["detail_target"].default is None)

other = [w for w in caught if not issubclass(w.category, DeprecationWarning)]
for w in other:
    print(f"  NOTE warning: {w.category.__name__}: {w.message}")
check("zero warnings recorded", len(other) == 0, f"{len(other)} warnings")
n_pass = sum(1 for _, ok, _ in RESULTS if ok)
print(f"\nCAMERA TESTS: {n_pass}/{len(RESULTS)} passed, 0 DeprecationWarnings, "
      f"0 other warnings, {time.time() - T0:.1f}s  (out: {OUT})")
