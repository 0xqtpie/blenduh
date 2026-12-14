"""Live Blender 5.3.1 verification for blenduh.motion (Tool 6).

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_motion.py -- [out_dir]

DeprecationWarning is promoted to an error; any other warning is recorded and fails the run.
Exits non-zero (3) on the first failed check.
"""

import math
import os
import sys
import tempfile
import time
import warnings

warnings.simplefilter("error", DeprecationWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "skills", "blender-production", "tools")
sys.path.insert(0, TOOLS)

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_motion_")
os.makedirs(OUT, exist_ok=True)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not cond:
        raise AssertionError(f"{name} {detail}")


def codes(verdict, kind="fails"):
    return sorted({i["code"] for i in verdict[kind]})


def box(name, lo, hi, collection="HERO"):
    """Axis-aligned box mesh with vertices in WORLD coordinates and origin at (0,0,0)."""
    B.remove_if_exists(name, "OBJECT")
    B.remove_if_exists(name, "MESH")
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    verts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
             (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    B.link_to_collection(ob, collection)
    return ob


def world_verts(ob):
    bpy.context.view_layer.update()
    mw = ob.matrix_world
    return np.array([tuple(mw @ v.co) for v in ob.data.vertices])


def fcurves_of(ob):
    from bpy_extras import anim_utils
    ad = ob.animation_data
    cb = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
    return list(cb.fcurves)


def eval_at(ob, path, index, frame):
    sc = bpy.context.scene
    sc.frame_set(frame)
    v = ob.path_resolve(path)
    return v[index] if index >= 0 else v


timings = {}

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)

    import blenduh as B
    from blenduh import motion as M

    print("== 0. module surface")
    for verb in M.__all__:
        check(f"B.{verb} exported", getattr(B, verb, None) is getattr(M, verb))
    B.new_scene(engine="BLENDER_EEVEE", fps=24, frame_start=1, frame_end=48, quality="draft")
    sc = bpy.context.scene
    vl = bpy.context.view_layer

    # ------------------------------------------------------------------------------------
    print("== 1. set_pivot")
    cube = box("PivotCube", (-0.5, -0.5, 0.0), (0.5, 0.5, 1.0))
    cube.rotation_euler = (0.3, -0.2, 0.7)
    cube.scale = (1.5, 0.8, 1.2)
    cube.location = (0.4, -0.3, 0.2)
    kid = box("PivotKid", (2, 2, 2), (2.2, 2.2, 2.2))
    kid.parent = cube
    vl.update()
    kid_mw = kid.matrix_world.copy()
    before = world_verts(cube)
    target = Vector((1.0, 0.5, -0.5))
    B.set_pivot(cube, target)
    after = world_verts(cube)
    check("set_pivot keeps every vertex in world space", np.abs(after - before).max() < 1e-5,
          f"max dev {np.abs(after - before).max():.2e}")
    check("set_pivot moves origin to world_pos", (cube.matrix_world.translation - target).length < 1e-6)
    check("set_pivot keeps child matrix_world", max(abs(a - b) for ra, rb in zip(kid.matrix_world, kid_mw)
                                                    for a, b in zip(ra, rb)) < 1e-6)

    # ------------------------------------------------------------------------------------
    print("== 2. parent_at")
    pa = box("ParentBody", (-0.2, -0.2, 0.0), (0.2, 0.2, 0.4))
    pa.rotation_euler = (0.0, 0.0, 0.6)
    pa.location = (3.0, 0.0, 0.0)
    ch = box("ChildArm", (2.9, -0.05, 0.35), (3.1, 0.05, 0.9))
    vl.update()
    ch_before = world_verts(ch)
    pivot = Vector((3.0, 0.0, 0.4))
    B.parent_at(ch, pa, pivot=pivot)
    check("parent_at: parent set, OBJECT type", ch.parent is pa and ch.parent_type == "OBJECT")
    check("parent_at: matrix_parent_inverse is identity",
          all(abs(a - b) < 1e-9 for ra, rb in zip(ch.matrix_parent_inverse, Matrix.Identity(4)) for a, b in zip(ra, rb)))
    check("parent_at keeps child world verts", np.abs(world_verts(ch) - ch_before).max() < 1e-5)
    check("parent_at pivot is child origin", (ch.matrix_world.translation - pivot).length < 1e-6)
    p_local = pa.matrix_world.inverted() @ pivot
    pa.rotation_euler.z += 0.5
    vl.update()
    check("child follows parent about the pivot", (ch.matrix_world.translation - pa.matrix_world @ p_local).length < 1e-5
          and np.abs(world_verts(ch) - ch_before).max() > 0.01)
    pa.rotation_euler.z -= 0.5
    vl.update()

    # ------------------------------------------------------------------------------------
    print("== 3. key (slotted actions)")
    kc = box("KeyCube", (-0.1, -0.1, 0.0), (0.1, 0.1, 0.2))
    kc.location = (6, 0, 0)
    fcs = B.key(kc, "location", {1: (6, 0, 0), 24: (6, 0, 0.2), 48: (6.5, 0, 0)})
    ad = kc.animation_data
    check("action + slot bound", ad.action is not None and ad.action_slot is not None
          and ad.action_slot.target_id_type == "OBJECT", f"{ad.action.name} {ad.action_slot.identifier}")
    check("no legacy action.fcurves", "fcurves" not in ad.action.bl_rna.properties)
    check("3 location fcurves x 3 keys", len(fcs) == 3 and all(len(fc.keyframe_points) == 3 for fc in fcs))
    check("interp/handles set after insert",
          all(kp.interpolation == "BEZIER" and kp.handle_left_type == "AUTO_CLAMPED"
              and kp.handle_right_type == "AUTO_CLAMPED" and kp.easing == "EASE_IN_OUT"
              for fc in fcs for kp in fc.keyframe_points))
    check("keys evaluate", abs(eval_at(kc, "location", 2, 24) - 0.2) < 1e-6
          and abs(eval_at(kc, "location", 0, 48) - 6.5) < 1e-6)
    check("AUTO_CLAMPED: no overshoot past 0.2 hold", max(eval_at(kc, "location", 2, f) for f in range(1, 49)) <= 0.2 + 1e-6)
    B.key(kc, "rotation_euler", {1: 0.0, 24: math.radians(45)}, index=2)
    zf = [fc for fc in fcurves_of(kc) if fc.data_path == "rotation_euler"]
    check("rotation_euler index=2 single channel", len(zf) == 1 and zf[0].array_index == 2
          and abs(eval_at(kc, "rotation_euler", 2, 24) - math.radians(45)) < 1e-6)
    B.key(kc, "rotation_euler", {24: math.radians(30)}, index=2)
    check("re-key same frame replaces (no duplicate)", len(zf[0].keyframe_points) == 2
          and abs(eval_at(kc, "rotation_euler", 2, 24) - math.radians(30)) < 1e-6)
    B.key(kc, "scale", {1: 1.0, 12: 1.2}, index=0, interpolation="LINEAR", ease="AUTO", handle_type="VECTOR")
    sf = [fc for fc in fcurves_of(kc) if fc.data_path == "scale"][0]
    check("LINEAR/VECTOR options honoured", all(kp.interpolation == "LINEAR" and kp.handle_left_type == "VECTOR"
                                                for kp in sf.keyframe_points))
    try:
        B.key(kc, "location", {1: 0.5})
        ok = False
    except ValueError:
        ok = True
    check("scalar on vector prop without index raises", ok)
    rig_k = B.make_armature_chain("KeyRig", [(8, 0, 0), (8, 0, 0.5), (8, 0, 1.0)])
    bname = rig_k["blenduh_chain"][1]
    pfc = B.key(rig_k, f'pose.bones["{bname}"].rotation_euler', {1: 0.0, 20: math.radians(30)}, index=0)
    check("pose bone key: rotation_mode -> XYZ, grouped by bone",
          rig_k.pose.bones[bname].rotation_mode == "XYZ" and pfc[0].group is not None and pfc[0].group.name == bname)
    check("pose bone key on OBJECT slot evaluates",
          rig_k.animation_data.action_slot.target_id_type == "OBJECT"
          and abs(eval_at(rig_k, f'pose.bones["{bname}"].rotation_euler', 0, 20) - math.radians(30)) < 1e-6)
    B.key(kc, "location", {60: (6, 1, 0)}, action_name="KeyCubeAlt")
    check("action_name binds a named action", kc.animation_data.action.name == "KeyCubeAlt"
          and kc.animation_data.action_slot is not None)

    # ------------------------------------------------------------------------------------
    print("== 4. key_with_overshoot / stagger_keys")
    oc = box("OverCube", (-0.1, -0.1, 0.0), (0.1, 0.1, 0.2))
    oc.location = (7, 0, 0)
    keys = B.key_with_overshoot(oc, "location", 1, 30, 0.0, 1.0, overshoot_pct=0.1, settle_frames=8,
                                anticipation_pct=0.15, anticipation_frames=5, index=2)
    zs = [eval_at(oc, "location", 2, f) for f in range(1, 31)]
    check("overshoot keys: anticipation/peak/settle/final", len(keys) == 5, str(keys))
    check("anticipation dips below start", min(zs) < -0.1, f"min {min(zs):.3f}")
    check("overshoot peaks ~10% past target", 1.08 < max(zs) < 1.12, f"max {max(zs):.4f}")
    check("damped settle undershoots then lands", min(zs[25:29]) < 1.0 - 0.01 and abs(zs[-1] - 1.0) < 1e-6,
          f"{[round(z, 3) for z in zs[22:]]}")
    vkeys = B.key_with_overshoot(oc, "scale", 1, 20, (1, 1, 1), (1.2, 1.2, 1.2), overshoot_pct=0.08)
    check("vector overshoot", abs(eval_at(oc, "scale", 0, 20) - 1.2) < 1e-6 and len(vkeys) == 4)
    chain = [box(f"Stag{i}", (9 + i * 0.3, 0, 0), (9.2 + i * 0.3, 0.2, 0.2)) for i in range(3)]
    res = B.stagger_keys(chain, "rotation_euler", {1: 0.0, 20: math.radians(40)}, offset_frames=3, index=1)
    firsts = [fcs[0].keyframe_points[0].co.x for fcs in res]
    check("stagger offsets 0/3/6", firsts == [1.0, 4.0, 7.0], str(firsts))
    res2 = B.stagger_keys([rig_k, rig_k], [f'pose.bones["{n}"].rotation_euler' for n in rig_k["blenduh_chain"]],
                          [{30: 0.0, 40: 0.3}, {30: 0.0, 40: 0.4}], offset_frames=2, index=2)
    check("stagger across pose bones (prop list + per-object values)",
          res2[1][0].keyframe_points[0].co.x == 32.0 and abs(res2[1][0].keyframe_points[1].co.y - 0.4) < 1e-6)

    # ------------------------------------------------------------------------------------
    print("== 5. make_armature_chain")
    t0 = time.time()
    rig = B.make_armature_chain("IKArm", [(0, -3, 0), (0, -3, 1), (0, -3, 2)], bone_names=["upper", "fore"],
                                ik_target=True, pole_target=True)
    vl.update()
    arm = rig.data
    check("no armature.layers on 5.x", "layers" not in arm.bl_rna.properties)
    check("bone collections Deform/Controls", sorted(c.name for c in arm.collections) == ["Controls", "Deform"]
          and len(arm.collections["Deform"].bones) == 2)
    check("collinear chain pre-bent", bool(rig["blenduh_prebent"]))
    check("IK on last bone, chain_count=2, pole set",
          rig.pose.bones["fore"].constraints[0].type == "IK" and rig.pose.bones["fore"].constraints[0].chain_count == 2
          and rig.pose.bones["fore"].constraints[0].pole_target is rig)
    check("bone colors themed", rig.pose.bones["CTRL_ik_IKArm"].color.palette == "THEME01"
          and arm.bones["upper"].color.palette == "THEME03")

    def rest_pop(r, names):
        mw = r.matrix_world
        return max(max((mw @ r.pose.bones[n].tail - mw @ r.data.bones[n].tail_local).length,
                       (mw @ r.pose.bones[n].head - mw @ r.data.bones[n].head_local).length) for n in names)

    pop = rest_pop(rig, ["upper", "fore"])
    check("0.0 rest-pose pop with exact pole angle", pop < 5e-5,
          f"pop {pop:.2e}, pole_angle {math.degrees(rig['blenduh_pole_angle']):.2f} deg")

    def reach(r, ctrl, tip_bone, want):
        pb = r.pose.bones[ctrl]
        m = pb.matrix.copy()
        m.translation = r.matrix_world.inverted() @ Vector(want)
        pb.matrix = m
        vl.update()
        return (r.matrix_world @ r.pose.bones[tip_bone].tail - Vector(want)).length

    err = reach(rig, "CTRL_ik_IKArm", "fore", (0.0, -2.4, 1.3))
    check("IK reaches target exactly (pole chain)", err < 1e-3, f"err {err:.2e}")
    elbow = rig.matrix_world @ rig.pose.bones["fore"].head
    pole_w = rig.matrix_world @ rig.pose.bones["CTRL_pole_IKArm"].head
    check("elbow bends toward pole", (elbow - Vector((0, -3, 1))).dot(pole_w - Vector((0, -3, 1))) > 0)

    rig2 = B.make_armature_chain("HingeArm", [(1.5, -3, 0), (1.5, -3, 0.8), (1.5, -3, 1.6), (1.5, -3, 2.2)],
                                 ik_target=True, hinge_axis=(1, 0, 0))
    vl.update()
    names2 = list(rig2["blenduh_chain"])
    check("hinge roll: local Z == hinge axis", all(abs((rig2.data.bones[n].matrix_local.to_3x3() @ Vector((0, 0, 1))).dot(Vector((1, 0, 0)))) > 0.999
                                                   for n in names2))
    check("hinge IK locks X/Y", all(rig2.pose.bones[n].lock_ik_x and rig2.pose.bones[n].lock_ik_y
                                    and rig2.pose.bones[n].rotation_mode == "XYZ" for n in names2))
    pop2 = rest_pop(rig2, names2)
    check("hinge chain 0.0 rest pop", pop2 < 5e-5, f"pop {pop2:.2e}")
    err2 = reach(rig2, "CTRL_ik_HingeArm", names2[-1], (1.5, -2.2, 1.2))
    check("hinge IK reaches planar target", err2 < 1e-3, f"err {err2:.2e}")

    pole_obj = bpy.data.objects.new("PoleEmpty", None)
    B.link_to_collection(pole_obj, "HERO")
    pole_obj.location = (3.6, -2.2, 1.1)
    rig3 = B.make_armature_chain("OffPlane", [(3, -3, 0), (3.2, -3.1, 1.0), (3, -3, 2)], ik_target=True,
                                 pole_target=pole_obj)
    vl.update()
    pop3 = rest_pop(rig3, rig3["blenduh_chain"])
    check("off-plane pole Object: 0.0 rest pop", pop3 < 1e-4 and not rig3["blenduh_prebent"],
          f"pop {pop3:.2e} angle {math.degrees(rig3['blenduh_pole_angle']):.1f}")
    rig_again = B.make_armature_chain("IKArm", [(0, -3, 0), (0, -3, 1), (0, -3, 2)], ik_target=True)
    check("rebuild is idempotent (no .001)", rig_again.name == "IKArm" and "IKArm.001" not in bpy.data.objects
          and "IKArm_Data.001" not in bpy.data.armatures)
    part = box("ForePart", (-0.05, -3.05, 1.1), (0.05, -2.95, 1.9))
    vl.update()
    pv = world_verts(part)
    B.parent_at(part, rig_again, bone_name=rig_again["blenduh_chain"][1])
    check("bone parenting keeps matrix_world (no tail jump)", part.parent_type == "BONE"
          and np.abs(world_verts(part) - pv).max() < 1e-5)
    fore_pb = rig_again.pose.bones[rig_again["blenduh_chain"][1]]
    rel0 = (rig_again.matrix_world @ fore_pb.matrix).inverted() @ part.matrix_world.translation
    err4 = reach(rig_again, "CTRL_ik_IKArm", rig_again["blenduh_chain"][1], (0.0, -2.5, 1.4))
    rel1 = (rig_again.matrix_world @ fore_pb.matrix).inverted() @ part.matrix_world.translation
    check("bone-parented part follows the IK bone", err4 < 1e-3 and (rel1 - rel0).length < 1e-5
          and (part.matrix_world.translation - Vector((0, -3, 1.5))).length > 0.05,
          f"err {err4:.2e} rel drift {(rel1 - rel0).length:.2e}")
    timings["armature"] = time.time() - t0

    # ------------------------------------------------------------------------------------
    print("== 6. analyze_motion")
    # Robotic cube: LINEAR constant-speed slide, then a one-frame teleport.
    robo = box("RoboCube", (-0.1, -0.1, 0.0), (0.1, 0.1, 0.2))
    robo.location = (3, 3, 0)
    B.key(robo, "location", {1: (3, 3, 0), 24: (5, 3, 0), 25: (5, 5, 0), 48: (7, 5, 0)},
          interpolation="LINEAR", handle_type="VECTOR")
    t0 = time.time()
    vr = B.analyze_motion(robo)
    timings["analyze_robo"] = time.time() - t0
    check("robotic cube FAILS", not vr["ok"], str(codes(vr)))
    check("MOT_TELEPORT at f25", "MOT_TELEPORT" in codes(vr) and 25 in vr["stats"]["teleport_frames"],
          str(vr["stats"]["teleport_frames"]))
    check("MOT_CONSTANT_SPEED (fail)", "MOT_CONSTANT_SPEED" in codes(vr), f"frac {vr['stats']['constant_speed_fraction']}")
    check("linear keys warned", "MOT_LINEAR_KEYS" in codes(vr, "warns"))
    check("stats: speed/jerk/frames", len(vr["stats"]["speed_mps"]) == 48 and vr["stats"]["fps"] == 24.0
          and vr["stats"]["jerk"]["max"] > 0)

    # Organic articulated arm: pedestal -> 3 links, pivoted + parented, overshoot + stagger.
    ped = box("Pedestal", (-0.2, -0.2, 0.0), (0.2, 0.2, 0.2))
    l1 = box("Link1", (-0.06, -0.06, 0.15), (0.06, 0.06, 0.75))
    l2 = box("Link2", (-0.045, -0.045, 0.70), (0.045, 0.045, 1.20))
    l3 = box("Link3", (-0.035, -0.035, 1.16), (0.035, 0.035, 1.50))
    B.parent_at(l1, ped, pivot=(0, 0, 0.2))
    B.parent_at(l2, l1, pivot=(0, 0, 0.75))
    B.parent_at(l3, l2, pivot=(0, 0, 1.2))
    for k, (link, ang) in enumerate(((l1, 35), (l2, 40), (l3, 30))):
        B.key_with_overshoot(link, "rotation_euler", 1 + 3 * k, 30 + 3 * k, 0.0, math.radians(ang),
                             overshoot_pct=0.08, settle_frames=8,
                             anticipation_pct=0.12 if k == 0 else 0.0, index=1)
    t0 = time.time()
    vo = B.analyze_motion(l3)
    timings["analyze_arm"] = time.time() - t0
    check("organic overshoot arm PASSES", vo["ok"], f"fails {codes(vo)} warns {codes(vo, 'warns')}")
    check("organic arm: no constant speed / pops / teleports",
          not vo["stats"]["constant_speed_runs"] and not vo["stats"]["velocity_pop_frames"]
          and not vo["stats"]["teleport_frames"], str(vo["stats"]["velocity_pop_frames"]))
    vb = B.analyze_motion(l1)
    check("staggered chain: no simultaneous-keys warn", "MOT_SIMULTANEOUS_KEYS" not in codes(vb, "warns")
          and vb["stats"]["animated_properties"] == 3, f"ratio {vb['stats']['simultaneous_key_ratio']}")

    stiff = box("StiffCube", (-0.1, -0.1, 0.0), (0.1, 0.1, 0.2))
    stiff.location = (-3, 3, 0)
    for prop, a, b in (("location", (-3, 3, 0), (-3, 4, 0.5)), ("rotation_euler", (0, 0, 0), (0, 0, 1.0)),
                       ("scale", (1, 1, 1), (1.3, 1.3, 1.3))):
        B.key(stiff, prop, {1: a, 40: b})
    vs = B.analyze_motion(stiff, frame_start=1, frame_end=48)
    check("MOT_SIMULTANEOUS_KEYS on everything-together cube", "MOT_SIMULTANEOUS_KEYS" in codes(vs, "warns"),
          f"ratio {vs['stats']['simultaneous_key_ratio']}")
    check("MOT_STATIC not raised for end hold", "MOT_STATIC" not in codes(vs, "warns"))

    flip = box("FlipCube", (-0.1, -0.1, 0.0), (0.1, 0.1, 0.2))
    flip.location = (-4, 3, 0)
    B.key(flip, "rotation_euler", {1: 0.0, 10: 0.3, 11: 0.3 + math.radians(170), 30: 0.3 + math.radians(200)},
          index=2, interpolation="LINEAR")
    vf = B.analyze_motion(flip)
    check("MOT_ROTATION_FLIP caught", "MOT_ROTATION_FLIP" in codes(vf) and 11 in vf["stats"]["rotation_flip_frames"],
          str(vf["stats"]["rotation_flip_frames"]))
    still = box("StillCube", (-5.1, 2.9, 0.0), (-4.9, 3.1, 0.2))
    vst = B.analyze_motion(still, frame_start=1, frame_end=24)
    check("MOT_STATIC warn on motionless object", "MOT_STATIC" in codes(vst, "warns") and vst["ok"])
    loop = box("LoopCube", (-0.1, -0.1, 0.0), (0.1, 0.1, 0.2))
    loop.location = (-6, 3, 0)
    B.key(loop, "location", {1: (-6, 3, 0), 24: (-6, 3, 0.6), 48: (-6, 3, 0.1)})
    vlp = B.analyze_motion(loop, loop=True)
    check("loop closure checked", "MOT_LOOP_NOT_CLOSED" in codes(vlp)
          and abs(vlp["stats"]["end_pose_closure_m"] - 0.1) < 1e-4)
    vbone = B.analyze_motion((rig_k, rig_k["blenduh_chain"][1]), frame_start=1, frame_end=48)
    check("analyze (armature, bone) target", vbone["stats"]["object"] == f"KeyRig:{rig_k['blenduh_chain'][1]}"
          and vbone["stats"]["angular_speed"]["max"] > 0)

    # ------------------------------------------------------------------------------------
    print("== 7. check_joint_integrity")
    vj = B.check_joint_integrity([(ped, l1), (l1, l2), (l2, l3)])
    check("pivoted articulated arm: joints hold", vj["ok"] and vj["stats"]["max_drift_m"] < 1e-5,
          f"max drift {vj['stats']['max_drift_m']:.2e}")
    det = box("DetachedLink", (-0.045, -0.045, 0.70), (0.045, 0.045, 1.20))
    for o in (det,):
        o.location = (0.0, 0.0, 0.0)
    B.set_pivot(det, (0, 0, 0.75))
    det.location = (0.0, 0.3, 0.75)
    B.key(det, "location", {1: (0.0, 0.3, 0.75), 30: (0.25, 0.3, 0.6)})   # drifts on its own
    shadow = box("ShadowLink", (-0.06, 0.24, 0.15), (0.06, 0.36, 0.75))
    B.parent_at(shadow, ped, pivot=(0, 0.3, 0.2))
    B.key_with_overshoot(shadow, "rotation_euler", 1, 30, 0.0, math.radians(35), index=1)
    vd = B.check_joint_integrity([(shadow, det)])
    check("detached child caught: MOT_JOINT_DETACHED", "MOT_JOINT_DETACHED" in codes(vd)
          and vd["stats"]["max_drift_m"] > 0.05, f"drift {vd['stats']['max_drift_m']:.3f}")
    vx = B.check_joint_integrity([(l1, l2, (0, 0, 0.55), (0, 0, 0))], tolerance=0.002)
    check("explicit local anchors (4-tuple) hold", vx["ok"] and not vx["stats"]["joints"][0]["anchor_inferred"],
          f"drift {vx['stats']['max_drift_m']:.2e}")
    vbj = B.check_joint_integrity([((rig_again, rig_again["blenduh_chain"][1]), part)], frame_start=1, frame_end=5)
    check("(armature, bone) parent joint holds", vbj["ok"], f"drift {vbj['stats']['max_drift_m']:.2e}")

    # ------------------------------------------------------------------------------------
    print("== 8. check_ground_contact_and_clipping")
    sinker = box("Sinker", (-0.15, -0.15, 0.0), (0.15, 0.15, 0.3))
    sinker.location = (-2, -1, 0)
    B.key(sinker, "location", {1: (-2, -1, 0), 20: (-2, -1, -0.12), 40: (-2, -1, 0)})
    pillar = box("Pillar", (1.9, -1.15, 0.0), (2.1, -0.85, 1.0), collection="SET")
    rammer = box("Rammer", (-0.15, -0.15, 0.0), (0.15, 0.15, 0.3))
    rammer.location = (1.0, -1, 0)
    B.key(rammer, "location", {1: (1.0, -1, 0), 24: (3.0, -1, 0), 48: (3.0, -1, 0)})
    resting = box("RestingBlock", (-2.25, 1.75, 0.0), (-1.75, 2.25, 0.4))
    topper = box("Topper", (-2.1, 1.9, 0.4), (-1.9, 2.1, 0.6))     # face-touching contact
    B.set_pivot(topper, (-2.0, 2.0, 0.5))
    B.key(topper, "rotation_euler", {1: 0.0, 48: 0.5}, index=2)
    t0 = time.time()
    vg = B.check_ground_contact_and_clipping([sinker, rammer, topper], ground_z=0.0,
                                             static_objs=[pillar, resting])
    timings["clipping"] = time.time() - t0
    check("floor penetration caught", "MOT_GROUND_PENETRATION" in codes(vg)
          and abs(vg["stats"]["objects"]["Sinker"]["worst_penetration_m"] + 0.12) < 1e-4,
          f"{vg['stats']['objects']['Sinker']['worst_penetration_m']}")
    col = [c for c in vg["stats"]["collisions"] if {"Rammer", "Pillar"} == {c["a"], c["b"]}]
    check("BVH mesh collision Rammer x Pillar caught", "MOT_INTERPENETRATION" in codes(vg) and col
          and 5 < col[0]["frames"][0] < 20, str(col[0]["frames"][:3] if col else None))
    check("resting/touching contact is not a collision",
          not [c for c in vg["stats"]["collisions"] if "Topper" in (c["a"], c["b"])])
    check("Topper not reported floating (touches support)", not [w for w in vg["warns"] if w["object"] == "Topper"])
    adj = [(ped, l1), (l1, l2), (l2, l3)]
    va = B.check_ground_contact_and_clipping([l1, l2, l3], static_objs=[ped])
    check("hinged links overlap without allow_pairs", "MOT_INTERPENETRATION" in codes(va))
    vok = B.check_ground_contact_and_clipping([l1, l2, l3], static_objs=[ped], allow_pairs=adj)
    check("allow_pairs silences adjacent hinge overlap", vok["ok"] and len(vok["stats"]["allowed_pairs_skipped"]) == 3,
          f"fails {codes(vok)} skipped {vok['stats']['allowed_pairs_skipped']}")
    flyer = box("Flyer", (-0.1, -0.1, 1.0), (0.1, 0.1, 1.2))
    flyer.location = (-6, -2, 0)
    B.key(flyer, "location", {1: (-6, -2, 0), 48: (-6, -1.5, 0.3)})
    vfl = B.check_ground_contact_and_clipping([flyer])
    check("free-floating object warned", "MOT_FLOATING" in codes(vfl, "warns") and vfl["ok"])

    # ------------------------------------------------------------------------------------
    print("== 9. render_motion_filmstrip")
    floor = box("Floor", (-3, -2, -0.02), (3, 3, 0.0), collection="SET")
    keep_visible = {"Pedestal", "Link1", "Link2", "Link3", "Floor"}
    for o in bpy.data.objects:
        o.hide_render = o.type == "MESH" and o.name not in keep_visible
    cam_data = bpy.data.cameras.new("MotionCam")
    cam_data.lens = 35
    cam = bpy.data.objects.new("MotionCam", cam_data)
    B.link_to_collection(cam, "CAMERAS")
    cam.location = (0.35, -3.6, 0.95)
    cam.rotation_euler = (math.radians(87), 0, 0)
    sc.camera = cam
    sun_data = bpy.data.lights.new("Key", "SUN")
    sun_data.energy = 3.0
    sun = bpy.data.objects.new("Key", sun_data)
    B.link_to_collection(sun, "LIGHTS")
    sun.rotation_euler = (math.radians(50), 0, math.radians(30))
    film_path = os.path.join(OUT, "filmstrip.png")
    frame_before = sc.frame_current
    t0 = time.time()
    fr = B.render_motion_filmstrip(sc, film_path, num_frames=6, frame_start=1, frame_end=40, focus_obj=l3,
                                   quality="draft")
    timings["filmstrip"] = time.time() - t0
    check("filmstrip PNG written", os.path.isfile(fr["path"]) and os.path.getsize(fr["path"]) > 10_000,
          f"{fr['size']} {os.path.getsize(fr['path'])} B")
    check("frames: 6 incl. start/end/peak", len(fr["frames"]) == 6 and fr["frames"][0] == 1 and fr["frames"][-1] == 40
          and "PEAK" in fr["tags"].values(), f"{fr['frames']} {fr['tags']}")
    peak_f = vo["stats"]["frames"][int(np.argmax(vo["stats"]["speed_mps"][:40]))]
    check("speed-peak frame sampled", peak_f in fr["frames"], f"peak f{peak_f}")
    img = B.load_image_rgba_u8(fr["path"])
    check("PNG decodes at reported size", (img.shape[1], img.shape[0]) == tuple(fr["size"]))
    spark = img[-150:]
    cyan = np.sum((spark[..., 0] < 120) & (spark[..., 1] > 170) & (spark[..., 2] > 220))
    yellow = np.sum((spark[..., 0] > 240) & (spark[..., 1] > 200) & (spark[..., 2] < 40))
    check("sparkline drawn (curve + markers)", fr["sparkline"] and cyan > 200 and yellow > 30, f"cyan {cyan} yel {yellow}")
    tiles = img[:-150]
    check("tiles rendered (not blank)", float(tiles[..., :3].std()) > 8.0, f"std {tiles[..., :3].std():.1f}")
    check("view token 3 chars, alphabet-safe", len(fr["token"]) == 3 and all(c in B.TOKEN_ALPHABET for c in fr["token"]))
    check("render settings restored", sc.render.resolution_x == 640 and sc.frame_current == frame_before)
    fe = B.render_motion_filmstrip(sc, os.path.join(OUT, "filmstrip_even.png"), num_frames=4, frame_start=1,
                                   frame_end=40, focus_obj=l3, select_mode="EVEN", include_sparkline=False)
    check("EVEN mode, no sparkline", fe["frames"] == [1, 14, 27, 40] and not fe["sparkline"], str(fe["frames"]))
    with open(os.path.join(OUT, "token.txt"), "w") as fh:
        fh.write(fr["token"])

    # ------------------------------------------------------------------------------------
    print("== 10. render_mp4")
    mp4_path = os.path.join(OUT, "motion.mp4")
    t0 = time.time()
    mv = B.render_mp4(sc, mp4_path, quality="draft", frame_start=1, frame_end=12, engine="BLENDER_EEVEE")
    timings["mp4"] = time.time() - t0
    with open(mv["path"], "rb") as fh:
        head = fh.read(4096)
    check("mp4 exists, non-empty, ftyp box", os.path.isfile(mp4_path) and mv["bytes"] > 1000 and head[4:8] == b"ftyp",
          f"{mv['bytes']} B {head[8:12]!r}")
    check("mp4 metadata", mv["frame_count"] == 12 and mv["codec"] == "H264" and mv["engine"] == "BLENDER_EEVEE")
    with open(mv["path"], "rb") as fh:
        blob = fh.read()
    check("H.264 stream inside", b"avc1" in blob)
    imgs = sc.render.image_settings
    check("still output restored (IMAGE/PNG), range restored", imgs.media_type == "IMAGE" and imgs.file_format == "PNG"
          and (sc.frame_start, sc.frame_end) == (1, 48))

    print("== 11. render_mp4 engine='AUTO' + samples=")
    import inspect
    msig = inspect.signature(B.render_mp4).parameters
    check("render_mp4 signature: engine='AUTO', samples=None",
          msig["engine"].default == "AUTO" and msig["samples"].default is None)
    eng0 = sc.render.engine
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 77
    sc.render.resolution_x, sc.render.resolution_y = 800, 450
    before = (sc.render.engine, sc.cycles.samples, sc.eevee.taa_render_samples,
              sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage)
    auto_path = os.path.join(OUT, "motion_auto.mp4")
    t0 = time.time()
    ma = B.render_mp4(sc, auto_path, quality="draft", frame_start=1, frame_end=3, engine="AUTO", samples=16)
    timings["mp4_auto"] = time.time() - t0
    with open(ma["path"], "rb") as fh:
        blob = fh.read()
    check("AUTO inherits the scene's Cycles engine, samples=16 forwarded",
          ma["engine"] == "CYCLES" and ma["samples"] == 16, f"{ma['engine']} {ma['samples']}")
    check("AUTO mp4 valid (ftyp + avc1, 3 frames)", ma["bytes"] > 1000 and blob[4:8] == b"ftyp" and b"avc1" in blob
          and ma["frame_count"] == 3, f"{ma['bytes']} B")
    after = (sc.render.engine, sc.cycles.samples, sc.eevee.taa_render_samples,
             sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage)
    check("engine / samples / resolution restored", after == before, f"{before} -> {after}")
    check("still output restored after AUTO mp4", sc.render.image_settings.media_type == "IMAGE"
          and sc.render.image_settings.file_format == "PNG" and (sc.frame_start, sc.frame_end) == (1, 48))
    sc.render.engine = "BLENDER_EEVEE"
    me = B.render_mp4(sc, os.path.join(OUT, "motion_auto_eevee.mp4"), quality="draft", frame_start=1, frame_end=2)
    check("AUTO default on an EEVEE scene renders EEVEE", me["engine"] == "BLENDER_EEVEE"
          and sc.render.engine == "BLENDER_EEVEE")
    sc.render.engine = eng0

    other = [w for w in caught]

print("== warnings")
for w in other:
    print("  WARNING:", w.category.__name__, w.message, f"({w.filename}:{w.lineno})")
check("zero warnings recorded", len(other) == 0, f"{len(other)} warnings")
print(f"\nALL {len(RESULTS)} CHECKS PASSED  out={OUT}  timings={ {k: f'{v:.2f}s' for k, v in timings.items()} }")
