"""blenduh.motion — Tool 6: rigging, slotted-action authoring, motion QA, filmstrips, MP4.

Verified against Blender 5.3.1. Hard rules baked in:

* animation goes through ``_compat.get_or_create_channelbag`` (slotted actions; the removed
  ``action.fcurves`` / ``armature.layers`` are never touched),
* every ``keyframe_points.insert()`` is batched BEFORE interpolation / easing / handles are set
  (insert reallocates the C ``BezTriple`` array, so cached Keyframe refs go stale),
* parenting to objects or bones always restores ``matrix_world`` (no jumps),
* armatures use ``arm.collections`` + bone color palettes, collinear IK chains get a tiny rest
  pre-bend, and the pole angle comes from the exact EditBone formula (0.0 rest-pose pop),
* clipping checks build world-space ``BVHTree.FromPolygons`` trees (never local-space
  ``FromObject`` trees),
* MP4 export sets ``image_settings.media_type = 'VIDEO'`` BEFORE ``file_format = 'FFMPEG'``.

Audit functions return the shared ``{ok, fails, warns, stats}`` verdict.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
import time
import warnings

import numpy as np

# np.median lazily imports numpy.ma, whose float32 finfo probe emits a UserWarning under
# Blender's flush-to-zero FPU mode. Pre-import it once with exactly that message silenced.
with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message="The value of the smallest subnormal", category=UserWarning)
    import numpy.ma  # noqa: F401,E402

from . import _compat as C

try:
    import bpy
    from mathutils import Matrix, Vector
    from mathutils.bvhtree import BVHTree
except ImportError:  # pragma: no cover - only outside Blender
    bpy = None
    Matrix = Vector = BVHTree = None

__all__ = [
    # authoring
    "set_pivot", "parent_at", "key", "key_with_overshoot", "stagger_keys", "make_armature_chain",
    # QA
    "analyze_motion", "check_joint_integrity", "check_ground_contact_and_clipping",
    # review / export
    "render_motion_filmstrip", "render_mp4",
]

_INTERPOLATIONS = ("CONSTANT", "LINEAR", "BEZIER", "SINE", "QUAD", "CUBIC", "QUART", "QUINT",
                   "EXPO", "CIRC", "BACK", "BOUNCE", "ELASTIC")
_EASINGS = ("AUTO", "EASE_IN", "EASE_OUT", "EASE_IN_OUT")
_HANDLES = ("FREE", "ALIGNED", "VECTOR", "AUTO", "AUTO_CLAMPED")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _vl_update():
    bpy.context.view_layer.update()


def _vec(v) -> "Vector":
    return Vector(tuple(float(x) for x in v))


def _ensure_object_mode():
    ctx = bpy.context
    obj = ctx.view_layer.objects.active
    if obj is not None and obj.mode != "OBJECT":
        with ctx.temp_override(active_object=obj, object=obj):
            bpy.ops.object.mode_set(mode="OBJECT")


def _effective_fps(scene) -> float:
    return float(scene.render.fps) / float(scene.render.fps_base or 1.0)


def _split_path(path: str) -> tuple[str, str]:
    """Split ``'pose.bones["A.b"].rotation_euler'`` into owner path and attribute (bracket-aware)."""
    depth, quote, cut = 0, None, -1
    for i, ch in enumerate(path):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        elif ch == "." and depth == 0:
            cut = i
    if cut < 0:
        return "", path
    return path[:cut], path[cut + 1:]


_BONE_RE = re.compile(r'pose\.bones\[(["\'])(.+?)\1\]')


def _target_world_matrix(target, depsgraph=None):
    """World matrix of an Object, or of ``(armature_obj, bone_name)`` (evaluated pose)."""
    if isinstance(target, (tuple, list)):
        rig, bone = target
        ob = rig.evaluated_get(depsgraph) if depsgraph is not None else rig
        return ob.matrix_world @ ob.pose.bones[bone].matrix
    ob = target.evaluated_get(depsgraph) if depsgraph is not None else target
    return ob.matrix_world.copy()


def _target_name(target) -> str:
    if isinstance(target, (tuple, list)):
        return f"{target[0].name}:{target[1]}"
    return target.name


def _channelbag_fcurves(id_block):
    """F-Curves of the slot assigned to ``id_block`` (read-only; never creates data)."""
    ad = getattr(id_block, "animation_data", None)
    if ad is None or ad.action is None or ad.action_slot is None:
        return []
    from bpy_extras import anim_utils
    cb = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
    return list(cb.fcurves) if cb is not None else []


def _frame_range(scene, frame_start, frame_end, target=None) -> tuple[int, int]:
    f0 = frame_start
    f1 = frame_end
    if (f0 is None or f1 is None) and target is not None:
        # Union of the key ranges of the target and every animated ancestor (a child moves
        # whenever its parent does).
        ob = target[0] if isinstance(target, (tuple, list)) else target
        lo = hi = None
        while ob is not None:
            for fc in _channelbag_fcurves(ob):
                a, b = fc.range()
                lo = a if lo is None else min(lo, a)
                hi = b if hi is None else max(hi, b)
            ob = ob.parent
        if lo is not None and hi > lo:
            f0 = int(math.floor(lo)) if f0 is None else f0
            f1 = int(math.ceil(hi)) if f1 is None else f1
    f0 = int(scene.frame_start if f0 is None else f0)
    f1 = int(scene.frame_end if f1 is None else f1)
    if f1 < f0:
        raise ValueError(f"frame_end ({f1}) < frame_start ({f0})")
    return f0, f1


# ---------------------------------------------------------------------------
# 1. Pivots & parenting
# ---------------------------------------------------------------------------

def set_pivot(obj, world_pos):
    """Move ``obj``'s origin to ``world_pos`` without moving its geometry in world space.

    Mesh/curve data is shifted by the inverse offset (shape keys included for meshes, a shared
    mesh is made single-user first) and direct children keep their exact ``matrix_world``.
    Objects without geometry (empties, lights, cameras) simply move. Call before keying the
    object's location (keys would override the new origin). Returns ``obj``.
    """
    _vl_update()
    mw = obj.matrix_world.copy()
    local = mw.inverted() @ _vec(world_pos)
    if local.length < 1e-12:
        return obj
    kids = [(c, c.matrix_world.copy()) for c in obj.children]
    data = obj.data
    if data is not None and hasattr(data, "transform"):
        if data.users > 1:
            obj.data = data = data.copy()
        if obj.type == "MESH":
            data.transform(Matrix.Translation(-local), shape_keys=True)
        else:
            data.transform(Matrix.Translation(-local))
        if hasattr(data, "update_tag"):
            data.update_tag()
    obj.matrix_world = mw @ Matrix.Translation(local)
    _vl_update()
    for child, cmw in kids:
        child.matrix_world = cmw
    _vl_update()
    return obj


def parent_at(child, parent, pivot=None, bone_name=None, keep_transform=True):
    """Parent ``child`` to ``parent`` (an Object, or a bone of an armature) cleanly.

    ``pivot`` (world position) first moves the child's origin there via :func:`set_pivot`, so
    the child rotates about the real joint. ``bone_name`` parents to that bone of the
    ``parent`` armature (``parent_type='BONE'``). ``matrix_parent_inverse`` is reset to
    identity and, with ``keep_transform``, ``child.matrix_world`` is restored, so nothing
    jumps (bone parenting is relative to the bone TAIL; restoring the matrix cancels that).
    Returns ``child``.
    """
    if child is parent:
        raise ValueError("parent_at: child and parent are the same object")
    if pivot is not None:
        set_pivot(child, pivot)
    _vl_update()
    mw = child.matrix_world.copy()
    child.parent = parent
    if bone_name:
        if parent.type != "ARMATURE":
            raise TypeError(f"parent_at: bone_name needs an ARMATURE parent, got {parent.type}")
        if bone_name not in parent.data.bones:
            raise KeyError(f"parent_at: bone {bone_name!r} not in {parent.name}; "
                           f"bones: {[b.name for b in parent.data.bones]}")
        child.parent_type = "BONE"
        child.parent_bone = bone_name
    else:
        child.parent_type = "OBJECT"
    child.matrix_parent_inverse = Matrix.Identity(4)
    _vl_update()
    if keep_transform:
        child.matrix_world = mw
        _vl_update()
    return child


# ---------------------------------------------------------------------------
# 2. Keyframing (Blender 5.x slotted actions)
# ---------------------------------------------------------------------------

def _prop_length(obj, prop) -> int:
    try:
        val = obj.path_resolve(prop)
    except ValueError as exc:
        raise ValueError(f"key: {obj.name} has no property path {prop!r}") from exc
    if isinstance(val, (str, bytes)):
        raise TypeError(f"key: {prop!r} is a string property; cannot keyframe")
    try:
        return len(val)
    except TypeError:
        return 0


def _prepare_rotation_mode(obj, prop):
    owner_path, attr = _split_path(prop)
    owner = obj.path_resolve(owner_path) if owner_path else obj
    mode = getattr(owner, "rotation_mode", None)
    if mode is None:
        return
    if attr == "rotation_euler" and mode in ("QUATERNION", "AXIS_ANGLE"):
        owner.rotation_mode = "XYZ"
    elif attr == "rotation_quaternion" and mode != "QUATERNION":
        owner.rotation_mode = "QUATERNION"
    elif attr == "rotation_axis_angle" and mode != "AXIS_ANGLE":
        owner.rotation_mode = "AXIS_ANGLE"


def _group_for(prop) -> str:
    m = _BONE_RE.search(prop)
    if m:
        return m.group(2)
    attr = _split_path(prop)[1]
    if attr in ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle",
                "scale", "delta_location", "delta_rotation_euler", "delta_scale"):
        return "Object Transforms"
    return ""


def key(obj, prop, frame_values, ease="EASE_IN_OUT", interpolation="BEZIER", index=-1,
        handle_type="AUTO_CLAMPED", action_name=None):
    """Keyframe ``obj.<prop>`` from ``{frame: value}`` through the Blender 5.x slotted action.

    ``prop`` is any path on the object: ``"location"``, ``"rotation_euler"``, ``"scale"``,
    ``'pose.bones["Fore"].rotation_euler'``, custom props, ... Values are tuples for whole
    vectors (``index=-1``) or scalars for one channel (``index=2`` -> Z). The rotation mode of
    the owner (object or pose bone) is switched to match the keyed rotation property.

    All keys are inserted first (``options={'FAST'}``), THEN interpolation / easing /
    ``handle_type`` are set by re-indexing ``fc.keyframe_points`` (insert reallocates the
    BezTriple array), then ``fc.update()`` runs once. ``AUTO_CLAMPED`` keeps holds flat
    (``AUTO`` overshoots plateaus). Returns the list of touched F-Curves.
    """
    interpolation = str(interpolation).upper()
    ease = str(ease).upper()
    handle_type = str(handle_type).upper()
    if interpolation not in _INTERPOLATIONS:
        raise ValueError(f"key: interpolation must be one of {_INTERPOLATIONS}; got {interpolation!r}")
    if ease not in _EASINGS:
        raise ValueError(f"key: ease must be one of {_EASINGS}; got {ease!r}")
    if handle_type not in _HANDLES:
        raise ValueError(f"key: handle_type must be one of {_HANDLES}; got {handle_type!r}")
    if not frame_values:
        raise ValueError("key: frame_values is empty")

    n = _prop_length(obj, prop)
    index = int(index)
    if n == 0 and index not in (-1, 0):
        raise IndexError(f"key: {prop!r} is a scalar; index must be -1 or 0, got {index}")
    if n and index >= n:
        raise IndexError(f"key: {prop!r} has {n} channels; index {index} out of range")

    # Normalize to {channel: [(frame, value), ...]}
    channels: dict[int, list[tuple[float, float]]] = {}
    for frame, value in sorted(frame_values.items(), key=lambda kv: float(kv[0])):
        if isinstance(value, (int, float)):
            if n and index < 0:
                raise ValueError(f"key: {prop!r} has {n} channels; pass a {n}-tuple or set index=")
            ch = max(index, 0)
            channels.setdefault(ch, []).append((float(frame), float(value)))
        else:
            vals = [float(v) for v in value]
            if index >= 0:
                raise ValueError(f"key: index={index} expects scalar values, got {value!r}")
            if len(vals) != n:
                raise ValueError(f"key: {prop!r} needs {n} values per key, got {len(vals)}")
            for ch, v in enumerate(vals):
                channels.setdefault(ch, []).append((float(frame), v))

    _prepare_rotation_mode(obj, prop)
    cb = C.get_or_create_channelbag(obj, action_name=action_name)
    group = _group_for(prop)
    touched = []
    for ch, pairs in channels.items():
        fc = cb.fcurves.ensure(prop, index=ch, group_name=group)
        for f, v in pairs:                                  # 1) batch ALL inserts first
            fc.keyframe_points.insert(f, v, options={"FAST"})
        want = {round(f, 4) for f, _ in pairs}
        for kp in fc.keyframe_points:                       # 2) re-index after reallocation
            if round(kp.co.x, 4) in want:
                kp.interpolation = interpolation
                kp.easing = ease
                kp.handle_left_type = handle_type
                kp.handle_right_type = handle_type
        fc.update()                                         # 3) one update
        touched.append(fc)
    return touched


def _lerp_vals(a, b, t):
    if isinstance(a, (int, float)):
        return float(a) + (float(b) - float(a)) * t
    return tuple(float(x) + (float(y) - float(x)) * t for x, y in zip(a, b))


def key_with_overshoot(obj, prop, frame_start, frame_end, start_val, end_val, overshoot_pct=0.08,
                       settle_frames=8, anticipation_pct=0.0, anticipation_frames=4, index=-1):
    """Pixar-style anticipation -> main move -> overshoot -> damped settle (editable Bezier).

    Over ``[frame_start, frame_end]``: optional anticipation (``anticipation_pct`` of the move,
    pulled back over ``anticipation_frames``), the main move peaking past the target by
    ``overshoot_pct`` at ``frame_end - settle_frames``, a damped counter-swing of
    ``0.28 * overshoot`` (2nd-order spring ratio), and the final value at ``frame_end``.
    ``AUTO_CLAMPED`` Bezier keys keep every extreme flat. Values may be scalars or tuples.
    Returns ``{frame: value}`` of the keys written.
    """
    f0, f1 = float(frame_start), float(frame_end)
    if f1 - f0 < 4:
        raise ValueError("key_with_overshoot: need at least 4 frames between start and end")
    a, b = start_val, end_val
    keys = {int(round(f0)): a}
    move_start = f0
    if anticipation_pct > 0.0:
        fa = f0 + max(1.0, float(anticipation_frames))
        keys[int(round(fa))] = _lerp_vals(a, b, -float(anticipation_pct))
        move_start = fa
    settle = float(settle_frames)
    if overshoot_pct > 0.0:
        settle = max(2.0, min(settle, 0.45 * (f1 - move_start)))
        f_peak = f1 - settle
        if f_peak - move_start < 2:
            raise ValueError("key_with_overshoot: range too short for anticipation + settle")
        keys[int(round(f_peak))] = _lerp_vals(a, b, 1.0 + float(overshoot_pct))
        f_under = f_peak + 0.5 * settle
        if int(round(f_under)) not in (int(round(f_peak)), int(round(f1))):
            keys[int(round(f_under))] = _lerp_vals(a, b, 1.0 - 0.28 * float(overshoot_pct))
    keys[int(round(f1))] = b
    key(obj, prop, keys, ease="EASE_IN_OUT", interpolation="BEZIER", index=index,
        handle_type="AUTO_CLAMPED")
    return keys


def stagger_keys(objs, prop, frame_values, offset_frames=3, ease="EASE_IN_OUT", index=-1):
    """Overlapping action: key the same move down a chain, each part ``offset_frames`` later.

    ``prop`` may be one path or a list (one per object, e.g. several pose bones of one rig:
    ``stagger_keys([rig]*3, ['pose.bones["a"].rotation_euler', ...], ...)``).
    ``frame_values`` is a ``{frame: value}`` dict or a list of dicts (per-object amplitudes).
    Returns a list (per object) of touched F-Curve lists.
    """
    objs = list(objs)
    props = list(prop) if isinstance(prop, (list, tuple)) else [prop] * len(objs)
    if len(props) != len(objs):
        raise ValueError("stagger_keys: prop list length must match objs")
    if isinstance(frame_values, (list, tuple)):
        fvs = list(frame_values)
        if len(fvs) != len(objs):
            raise ValueError("stagger_keys: frame_values list length must match objs")
    else:
        fvs = [frame_values] * len(objs)
    out = []
    for k, (obj, p, fv) in enumerate(zip(objs, props, fvs)):
        shift = k * float(offset_frames)
        shifted = {float(f) + shift: v for f, v in fv.items()}
        out.append(key(obj, p, shifted, ease=ease, interpolation="BEZIER", index=index))
    return out


# ---------------------------------------------------------------------------
# 3. Armature chains (IK + exact pole angle)
# ---------------------------------------------------------------------------

def _signed_angle(a, b, n):
    ang = a.angle(b)
    return -ang if a.cross(b).angle(n) < 1 else ang


def _ik_pole_angle(base_eb, ik_eb, pole_head):
    """Research 08 §4.2: exact pole angle from EditBones (armature space): 0.0 rest pop."""
    pole_normal = (ik_eb.tail - base_eb.head).cross(pole_head - base_eb.head)
    proj = pole_normal.cross(base_eb.tail - base_eb.head)
    return _signed_angle(base_eb.x_axis, proj, base_eb.tail - base_eb.head)


def _perp_unit(d, hint=None):
    """Unit vector perpendicular to ``d`` (closest to ``hint`` when given)."""
    if hint is not None:
        h = _vec(hint)
        p = h - d * h.dot(d)
        if p.length > 1e-9:
            return p.normalized()
    for cand in ((0, 1, 0), (0, 0, 1), (1, 0, 0)):
        c = Vector(cand)
        if abs(c.dot(d)) < 0.9:
            return (c - d * c.dot(d)).normalized()
    return Vector((1, 0, 0))


def make_armature_chain(name, joints, bone_names=None, ik_target=None, pole_target=None,
                        hinge_axis=None, collection="HERO"):
    """Build a clean connected bone chain through world-space ``joints`` (>= 2 points).

    * Idempotent (replaces object ``name`` and armature ``<name>_Data``); the rig origin sits
      at ``joints[0]``.
    * Collinear chains get a tiny rest pre-bend (1.5% of chain length, toward the pole /
      perpendicular to ``hinge_axis``) so IK can always bend them.
    * ``ik_target``: ``True`` (control bone ``CTRL_ik_<name>`` at the tip), a world position
      (control bone there) or an Object. IK on the last bone, ``chain_count`` = chain length.
    * ``pole_target``: ``True`` (auto control bone on the bend side), a world position, or an
      Object; ``pole_angle`` from the exact EditBone formula (zero rest-pose pop).
    * ``hinge_axis``: rolls each bone so local Z == hinge axis, locks IK/rotation X/Y
      (planar mechanical hinge, XYZ Euler); otherwise bones use quaternions.
    * Bone collections ``Deform`` / ``Controls`` + color palettes (chain THEME03, IK THEME01,
      pole THEME09).

    Returns the armature Object; ``rig["blenduh_chain"]`` lists the chain bone names and
    ``rig["blenduh_pole_angle"]`` the computed pole angle (radians) when a pole is used.
    """
    pts = [_vec(p) for p in joints]
    if len(pts) < 2:
        raise ValueError("make_armature_chain: need at least 2 joints")
    nb = len(pts) - 1
    for i in range(nb):
        if (pts[i + 1] - pts[i]).length < 1e-6:
            raise ValueError(f"make_armature_chain: joints {i} and {i + 1} coincide (zero-length bone)")
    names = list(bone_names) if bone_names else [f"{name}_{i:02d}" for i in range(nb)]
    if len(names) != nb:
        raise ValueError(f"make_armature_chain: need {nb} bone names, got {len(names)}")

    _ensure_object_mode()
    C.remove_if_exists(name, "OBJECT")
    C.remove_if_exists(f"{name}_Data", "ARMATURE")
    arm = bpy.data.armatures.new(f"{name}_Data")
    rig = bpy.data.objects.new(name, arm)
    C.link_to_collection(rig, collection)
    origin = pts[0].copy()
    rig.location = origin
    arm.display_type = "OCTAHEDRAL"
    rig.show_in_front = True

    total_len = sum((pts[i + 1] - pts[i]).length for i in range(nb))
    chain_dir = (pts[-1] - pts[0]).normalized()
    pole_obj = pole_target if (pole_target is not None and hasattr(pole_target, "matrix_world")) else None
    ik_obj = ik_target if (ik_target is not None and hasattr(ik_target, "matrix_world")) else None
    pole_world = None
    if pole_obj is not None:
        _vl_update()
        pole_world = pole_obj.matrix_world.translation.copy()
    elif pole_target is not None and pole_target is not True and pole_target is not False:
        pole_world = _vec(pole_target)

    # Bend direction: toward the pole, else perpendicular to the hinge, else a stable default.
    mid = pts[len(pts) // 2] if len(pts) > 2 else (pts[0] + pts[1]) * 0.5
    if pole_world is not None:
        bend = _perp_unit(chain_dir, pole_world - mid)
    elif hinge_axis is not None:
        h = _vec(hinge_axis).normalized()
        bend = _perp_unit(chain_dir, h.cross(chain_dir))
    else:
        bend = _perp_unit(chain_dir)
        # Existing bend wins over the default direction.
        for p in pts[1:-1]:
            off = (p - pts[0]) - chain_dir * (p - pts[0]).dot(chain_dir)
            if off.length > 1e-6:
                bend = off.normalized()
                break

    prebent = False
    if nb >= 2:
        devs = [((p - pts[0]) - chain_dir * (p - pts[0]).dot(chain_dir)).length for p in pts[1:-1]]
        if max(devs) < 1e-4 * total_len:
            run = 0.0
            for i in range(1, nb):
                run += (pts[i] - pts[i - 1]).length
                pts[i] = pts[i] + bend * (0.015 * total_len * math.sin(math.pi * run / total_len))
            prebent = True
    if pole_target is True:
        pole_world = pts[len(pts) // 2] + bend * (0.5 * total_len)

    want_ik = ik_target is not None and ik_target is not False
    ik_name = f"CTRL_ik_{name}"
    pole_name = f"CTRL_pole_{name}"
    h_axis = _vec(hinge_axis).normalized() if hinge_axis is not None else None

    vl = bpy.context.view_layer
    vl.update()                                  # drop stale entries of removed objects
    for o in list(vl.objects):
        if o is not None and o.select_get():
            o.select_set(False)
    vl.objects.active = rig
    rig.select_set(True)
    pole_angle = None
    ctx = bpy.context
    with ctx.temp_override(active_object=rig, object=rig, selected_objects=[rig],
                           selected_editable_objects=[rig]):
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            eb = arm.edit_bones
            chain = []
            for i in range(nb):
                b = eb.new(names[i])
                b.head = pts[i] - origin
                b.tail = pts[i + 1] - origin
                if chain:
                    b.parent = chain[-1]
                    b.use_connect = True
                b.use_deform = True
                if h_axis is not None:
                    b.align_roll(h_axis)
                b.color.palette = "THEME03"
                chain.append(b)
            last_dir = (chain[-1].tail - chain[-1].head).normalized()
            tip_len = max(0.02, 0.25 * chain[-1].length)
            if want_ik and ik_obj is None:
                c = eb.new(ik_name)
                head = (pts[-1] if ik_target is True else _vec(ik_target)) - origin
                c.head = head
                c.tail = head + last_dir * tip_len
                c.use_deform = False
                c.color.palette = "THEME01"
            if want_ik and pole_world is not None and pole_obj is None:
                p = eb.new(pole_name)
                p.head = pole_world - origin
                p.tail = p.head + Vector((0, 0, tip_len))
                p.use_deform = False
                p.color.palette = "THEME09"
            if want_ik and pole_world is not None:
                pole_angle = _ik_pole_angle(chain[0], chain[-1], pole_world - origin)
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")   # EditBone refs are invalid from here on

    pb = rig.pose.bones
    for n in names:
        p = pb[n]
        if h_axis is not None:
            p.rotation_mode = "XYZ"
            p.lock_rotation = (True, True, False)
            p.lock_ik_x = True
            p.lock_ik_y = True
            p.lock_ik_z = False
        else:
            p.rotation_mode = "QUATERNION"
        p.color.palette = "THEME03"
    deform = arm.collections.new("Deform")
    for n in names:
        deform.assign(arm.bones[n])
    if want_ik:
        controls = arm.collections.new("Controls")
        ik = pb[names[-1]].constraints.new("IK")
        if ik_obj is not None:
            ik.target = ik_obj
        else:
            ik.target, ik.subtarget = rig, ik_name
            pb[ik_name].rotation_mode = "QUATERNION"
            pb[ik_name].color.palette = "THEME01"
            controls.assign(arm.bones[ik_name])
        ik.chain_count = nb                      # 0 would walk to the hierarchy root
        ik.use_stretch = False
        ik.iterations = 500
        if pole_world is not None:
            if pole_obj is not None:
                ik.pole_target = pole_obj
            else:
                ik.pole_target, ik.pole_subtarget = rig, pole_name
                pb[pole_name].rotation_mode = "QUATERNION"
                pb[pole_name].color.palette = "THEME09"
                controls.assign(arm.bones[pole_name])
            ik.pole_angle = float(pole_angle)
            rig["blenduh_pole_angle"] = float(pole_angle)
    rig["blenduh_chain"] = list(names)
    rig["blenduh_prebent"] = bool(prebent)
    _vl_update()
    return rig


# ---------------------------------------------------------------------------
# 4. Motion sampling & analysis
# ---------------------------------------------------------------------------

def _sample_transforms(target, frames, scene):
    """Per-frame evaluated world positions (n,3) and hemisphere-continuous quats (n,4)."""
    n = len(frames)
    pos = np.zeros((n, 3), dtype=np.float64)
    quat = np.zeros((n, 4), dtype=np.float64)
    orig = scene.frame_current
    try:
        for i, f in enumerate(frames):
            scene.frame_set(int(f))
            dg = bpy.context.evaluated_depsgraph_get()
            loc, rot, _scl = _target_world_matrix(target, dg).decompose()
            pos[i] = (loc.x, loc.y, loc.z)
            q = np.array([rot.w, rot.x, rot.y, rot.z], dtype=np.float64)
            if i and float(np.dot(quat[i - 1], q)) < 0.0:
                q = -q                                   # hemisphere continuity
            quat[i] = q
    finally:
        scene.frame_set(orig)
    return pos, quat


def _robust_sigma(x):
    x = np.asarray(x, dtype=np.float64)
    if x.size == 0:
        return 0.0, 0.0
    med = float(np.median(x))
    mad = float(np.median(np.abs(x - med)))
    return med, 1.4826 * mad


def _runs(mask, min_len=1):
    """Contiguous True runs as (start_idx, end_idx_inclusive)."""
    out, start = [], None
    for i, m in enumerate(list(mask) + [False]):
        if m and start is None:
            start = i
        elif not m and start is not None:
            if i - start >= min_len:
                out.append((start, i - 1))
            start = None
    return out


def _constant_runs(speed, moving_eps, window=6, cv_limit=0.05, flat_limit=0.004):
    """Robotic constant-speed runs (indices into ``speed``): 6-step windows that are moving,
    have CV < ``cv_limit`` AND near-zero step-to-step speed change (< ``flat_limit`` relative),
    so smooth Bezier peaks (whose speed always curves) are not mistaken for linear motion."""
    n = len(speed)
    hit = np.zeros(n, dtype=bool)
    for i in range(0, max(0, n - window + 1)):
        seg = speed[i:i + window]
        if np.all(seg > moving_eps):
            mean = float(np.mean(seg))
            cv = float(np.std(seg) / mean)
            flat = float(np.max(np.abs(np.diff(seg)))) / mean
            if cv < cv_limit and flat < flat_limit:
                hit[i:i + window] = True
    return _runs(hit, min_len=window)


def _simultaneous_key_stats(obj):
    """Fraction of animated properties (this object + descendants) keyed on the exact same
    frame set. Constant curves are ignored; vector components are merged per property."""
    blocks = [obj]
    if hasattr(obj, "children_recursive"):
        blocks += list(obj.children_recursive)
    props: dict[tuple[str, str], set] = {}
    linear = total = 0
    for blk in blocks:
        for fc in _channelbag_fcurves(blk):
            kps = fc.keyframe_points
            if len(kps) < 2:
                continue
            vals = [kp.co.y for kp in kps]
            for kp in kps:
                total += 1
                linear += kp.interpolation == "LINEAR"
            if max(vals) - min(vals) < 1e-6:
                continue
            frames = frozenset(round(kp.co.x, 3) for kp in kps)
            props.setdefault((blk.name, fc.data_path), set()).update(frames)
    sets = [frozenset(s) for s in props.values()]
    if not sets:
        return {"animated_properties": 0, "simultaneous_key_ratio": 0.0,
                "linear_key_ratio": (linear / total) if total else 0.0}
    counts: dict[frozenset, int] = {}
    for s in sets:
        counts[s] = counts.get(s, 0) + 1
    biggest = max(counts.values())
    return {"animated_properties": len(sets),
            "simultaneous_key_ratio": biggest / len(sets),
            "linear_key_ratio": (linear / total) if total else 0.0}


def analyze_motion(obj, frame_start=None, frame_end=None, fps=None, *, loop=False,
                   allow_constant_speed=False, dead_hold_seconds=1.0) -> dict:
    """Audit the evaluated world-space motion of ``obj`` (or ``(armature, bone_name)``).

    Samples ``matrix_world`` per frame via ``scene.frame_set`` + depsgraph (actions, NLA,
    constraints, parents and drivers all count) with quaternion hemisphere continuity, then
    computes speed (m/s), angular speed (rad/s), acceleration, jerk and flags:

    * ``MOT_TELEPORT`` (fail): one-frame jump > 6x the median step (and > max(1 cm, 25% of the
      object size)), or a > 45 deg rotation snap that is a 6x outlier.
    * ``MOT_VELOCITY_POP`` (fail): MAD-robust velocity discontinuity (one-frame change of the
      velocity vector >= half the peak speed and an 8-sigma outlier) or isolated speed spike;
      MAD-robust jerk spikes are reported in ``stats['jerk_spike_frames']``.
    * ``MOT_ROTATION_FLIP`` (fail): > 120 deg single-frame rotation jump.
    * ``MOT_CONSTANT_SPEED``: robotic constant linear/angular speed (6-frame window CV < 0.05
      with flat speed) -> fail when it covers >= 50% of moving frames, else warn
      (``allow_constant_speed=True`` for turntables / conveyors).
    * ``MOT_STATIC`` (warn): never moves, or interior dead holds >= ``dead_hold_seconds``.
    * ``MOT_SIMULTANEOUS_KEYS`` (warn): >= 3 animated properties (object + descendants) and
      >= 80% share the exact same key frames (everything starts/stops together).
    * ``MOT_LINEAR_KEYS`` (warn): > 35% of keyframes use LINEAR interpolation.
    * ``MOT_LOOP_NOT_CLOSED`` (fail, only with ``loop=True``): start/end pose mismatch.

    Returns ``_compat.make_verdict(fails, warns, stats)``.
    """
    scene = bpy.context.scene
    name = _target_name(obj)
    fps_val = float(fps) if fps else _effective_fps(scene)
    dt = 1.0 / max(fps_val, 1e-6)
    f0, f1 = _frame_range(scene, frame_start, frame_end, obj)
    frames = list(range(f0, f1 + 1))
    n = len(frames)
    if n < 3:
        raise ValueError(f"analyze_motion: need >= 3 frames, got range {f0}..{f1}")

    pos, quat = _sample_transforms(obj, frames, scene)
    size = 0.25
    if not isinstance(obj, (tuple, list)) and obj.type in ("MESH", "CURVE", "SURFACE", "FONT", "META"):
        orig = scene.frame_current
        scene.frame_set(f0)
        lo, hi = C.evaluated_world_bounds(obj)
        scene.frame_set(orig)
        size = max(1e-3, (hi - lo).length)

    steps = np.diff(pos, axis=0)                                  # (n-1, 3)
    step_dist = np.linalg.norm(steps, axis=1)
    step_speed = step_dist / dt                                   # m/s per step
    vel = np.gradient(pos, dt, axis=0)
    speed = np.linalg.norm(vel, axis=1)
    acc = np.gradient(vel, dt, axis=0)
    acc_mag = np.linalg.norm(acc, axis=1)
    jerk = np.gradient(acc, dt, axis=0)
    jerk_mag = np.linalg.norm(jerk, axis=1)
    qd = np.clip(np.abs(np.sum(quat[:-1] * quat[1:], axis=1)), 0.0, 1.0)
    ang_step = 2.0 * np.arccos(qd)                                # radians per step
    ang_speed = ang_step / dt                                     # rad/s
    ang_step_deg = np.degrees(ang_step)

    fails, warns = [], []
    max_step_speed = float(step_speed.max()) if step_speed.size else 0.0
    moving = (step_dist > 1e-5) | (ang_step_deg > 1e-3)

    # --- teleports & rotation flips ------------------------------------------------------
    nz = step_dist[step_dist > 1e-5]
    med_step = float(np.median(nz)) if nz.size else 0.0
    jump_floor = max(0.01, 0.25 * size)
    teleport_idx = [i for i in range(n - 1)
                    if step_dist[i] > jump_floor and (med_step == 0.0 or step_dist[i] > 6.0 * med_step)]
    nz_ang = ang_step_deg[ang_step_deg > 1e-3]
    med_ang = float(np.median(nz_ang)) if nz_ang.size else 0.0
    flip_idx = [i for i in range(n - 1) if ang_step_deg[i] > 120.0]
    snap_idx = [i for i in range(n - 1) if 45.0 < ang_step_deg[i] <= 120.0
                and (med_ang == 0.0 or ang_step_deg[i] > 6.0 * med_ang)]
    teleport_frames = [frames[i + 1] for i in sorted(set(teleport_idx) | set(snap_idx))]
    flip_frames = [frames[i + 1] for i in flip_idx]
    if teleport_frames:
        worst = max(float(step_dist[i]) for i in teleport_idx) if teleport_idx else 0.0
        fails.append({"code": "MOT_TELEPORT", "object": name, "value": round(worst, 4),
                      "limit": round(max(jump_floor, 6.0 * med_step), 4), "frames": teleport_frames,
                      "message": f"{len(teleport_frames)} one-frame jump(s) at f{teleport_frames[:6]}",
                      "fix": "remove CONSTANT/duplicate keys; add in-between keys"})
    if flip_frames:
        fails.append({"code": "MOT_ROTATION_FLIP", "object": name,
                      "value": round(float(max(ang_step_deg[i] for i in flip_idx)), 2), "limit": 120.0,
                      "frames": flip_frames, "message": f"rotation flip > 120 deg at f{flip_frames[:6]}",
                      "fix": "use quaternions / fix euler wrap or IK pole flip"})

    # --- velocity pops (MAD-robust) --------------------------------------------------------
    excluded = set(teleport_idx) | set(snap_idx) | set(flip_idx)
    keep = np.array([i not in excluded for i in range(n - 1)], dtype=bool)
    # Reference peak speeds WITHOUT the discontinuities, so one teleport cannot hide the rest.
    max_step_speed = float(step_speed[keep].max()) if keep.any() else 0.0
    max_ang = float(ang_speed[keep].max()) if keep.any() else 0.0
    vsteps = steps / dt                                           # (n-1, 3) step velocities
    dv = np.linalg.norm(np.diff(vsteps, axis=0), axis=1)         # (n-2,) between steps i, i+1
    med_dv, sig_dv = _robust_sigma(dv)
    dv_thresh = max(med_dv + 8.0 * sig_dv, 0.5 * max_step_speed, 1e-4 / dt)
    pop_idx = [i for i in range(len(dv)) if dv[i] > dv_thresh
               and i not in excluded and (i + 1) not in excluded]
    med_s, sig_s = _robust_sigma(step_speed)
    for i in range(1, n - 2):
        if i in excluded:
            continue
        nb_max = max(step_speed[i - 1], step_speed[i + 1])
        if step_speed[i] > max(med_s + 8.0 * sig_s, 3.0 * nb_max, 0.25 * max_step_speed, 1e-4 / dt):
            pop_idx.append(i)
    pop_frames = sorted({frames[i + 1] for i in pop_idx})
    if pop_frames:
        fails.append({"code": "MOT_VELOCITY_POP", "object": name,
                      "value": round(float(dv.max()) if dv.size else 0.0, 4),
                      "limit": round(dv_thresh, 4), "frames": pop_frames,
                      "message": f"velocity discontinuity at f{pop_frames[:6]}",
                      "fix": "BEZIER + AUTO_CLAMPED keys (B.key) instead of LINEAR/CONSTANT corners"})
    med_j, sig_j = _robust_sigma(jerk_mag[2:-2] if n >= 7 else jerk_mag)
    j_thresh = max(med_j + 8.0 * sig_j, 1e-6)
    jerk_spike_frames = [frames[i] for i in range(2, n - 2) if jerk_mag[i] > j_thresh]

    # --- robotic constant speed -------------------------------------------------------------
    lin_runs = _constant_runs(np.where(keep, step_speed, 0.0), max(0.05 * max_step_speed, 1e-4))
    ang_runs = _constant_runs(np.where(keep, ang_speed, 0.0), max(0.05 * max_ang, 1e-3))
    n_moving = int(moving.sum())
    covered = np.zeros(n - 1, dtype=bool)
    for a, b in lin_runs + ang_runs:
        covered[a:b + 1] = True
    const_frac = float(covered.sum()) / n_moving if n_moving else 0.0
    const_runs = ([{"kind": "linear", "start": frames[a], "end": frames[b + 1]} for a, b in lin_runs]
                  + [{"kind": "angular", "start": frames[a], "end": frames[b + 1]} for a, b in ang_runs])
    if const_runs and not allow_constant_speed:
        item = {"code": "MOT_CONSTANT_SPEED", "object": name, "value": round(const_frac, 3),
                "limit": 0.5, "runs": const_runs,
                "message": f"robotic constant speed over {const_frac:.0%} of moving frames",
                "fix": "ease in/out (BEZIER AUTO_CLAMPED) or B.key_with_overshoot"}
        (fails if const_frac >= 0.5 else warns).append(item)

    # --- static / dead holds ----------------------------------------------------------------
    still = (step_dist < 1e-4) & (ang_step_deg < 0.05)
    hold_len = max(4, int(round(dead_hold_seconds * fps_val)))
    dead = []
    if not moving.any():
        warns.append({"code": "MOT_STATIC", "object": name, "value": 0.0, "limit": "moves",
                      "message": f"no motion in f{f0}..f{f1}", "fix": "animate it or drop it from motion QA"})
    else:
        first_m = int(np.argmax(moving))
        last_m = int(len(moving) - 1 - np.argmax(moving[::-1]))
        for a, b in _runs(still, min_len=hold_len):
            if a > first_m and b < last_m:                        # interior holds only
                dead.append({"start": frames[a], "end": frames[b + 1]})
        if dead:
            warns.append({"code": "MOT_STATIC", "object": name, "value": len(dead), "limit": hold_len,
                          "holds": dead, "message": f"{len(dead)} dead hold(s) >= {hold_len} frames",
                          "fix": "add a moving hold (1-2% drift) or tighten timing"})

    # --- closure -----------------------------------------------------------------------------
    closure_pos = float(np.linalg.norm(pos[-1] - pos[0]))
    closure_ang = float(np.degrees(2.0 * np.arccos(min(1.0, abs(float(np.dot(quat[0], quat[-1])))))))
    if loop and (closure_pos > max(1e-3, 0.01 * size) or closure_ang > 0.5):
        fails.append({"code": "MOT_LOOP_NOT_CLOSED", "object": name, "value": round(closure_pos, 4),
                      "limit": round(max(1e-3, 0.01 * size), 4),
                      "message": f"loop end pose off by {closure_pos * 1000:.1f} mm / {closure_ang:.2f} deg",
                      "fix": "copy the first key to the last frame"})

    # --- key structure ----------------------------------------------------------------------
    key_stats = {"animated_properties": 0, "simultaneous_key_ratio": 0.0, "linear_key_ratio": 0.0}
    if not isinstance(obj, (tuple, list)):
        key_stats = _simultaneous_key_stats(obj)
    if key_stats["animated_properties"] >= 3 and key_stats["simultaneous_key_ratio"] >= 0.8:
        warns.append({"code": "MOT_SIMULTANEOUS_KEYS", "object": name,
                      "value": round(key_stats["simultaneous_key_ratio"], 3), "limit": 0.8,
                      "message": f"{key_stats['simultaneous_key_ratio']:.0%} of "
                                 f"{key_stats['animated_properties']} properties share identical keys",
                      "fix": "B.stagger_keys(...) for overlapping action"})
    if key_stats["linear_key_ratio"] > 0.35:
        warns.append({"code": "MOT_LINEAR_KEYS", "object": name,
                      "value": round(key_stats["linear_key_ratio"], 3), "limit": 0.35,
                      "message": f"{key_stats['linear_key_ratio']:.0%} LINEAR keyframes",
                      "fix": "interpolation='BEZIER' with AUTO_CLAMPED handles"})

    path_len = float(step_dist.sum())
    stats = {
        "object": name, "frame_range": [f0, f1], "fps": round(fps_val, 3), "frames": frames,
        "object_size_m": round(size, 4),
        "path_length_m": round(path_len, 5),
        "chord_m": round(closure_pos, 5),
        "speed_mps": [round(float(s), 5) for s in speed],
        "angular_speed_rps": [round(float(w), 5) for w in np.concatenate([ang_speed, ang_speed[-1:]])],
        "speed": {"mean": round(float(speed.mean()), 5), "max": round(float(speed.max()), 5)},
        "angular_speed": {"mean": round(float(ang_speed.mean()), 5) if ang_speed.size else 0.0,
                          "max": round(max_ang, 5)},
        "acceleration": {"mean": round(float(acc_mag.mean()), 5), "max": round(float(acc_mag.max()), 5)},
        "jerk": {"median": round(med_j, 4), "max": round(float(jerk_mag.max()), 4)},
        "jerk_spike_frames": jerk_spike_frames,
        "teleport_frames": teleport_frames,
        "velocity_pop_frames": pop_frames,
        "rotation_flip_frames": flip_frames,
        "constant_speed_runs": const_runs,
        "constant_speed_fraction": round(const_frac, 4),
        "dead_holds": dead,
        "end_pose_closure_m": round(closure_pos, 6),
        "end_pose_closure_deg": round(closure_ang, 4),
        **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in key_stats.items()},
    }
    return C.make_verdict(fails, warns, stats)


# ---------------------------------------------------------------------------
# 5. Joint integrity
# ---------------------------------------------------------------------------

def check_joint_integrity(joint_pairs, frame_start=None, frame_end=None, tolerance=0.002) -> dict:
    """Verify articulated joints stay attached over every frame.

    ``joint_pairs``: ``[(parent, child, anchor_on_parent_local, anchor_on_child_local), ...]``
    or ``[(parent, child), ...]``; ``parent`` may be ``(armature, bone_name)``. With 2-tuples
    the anchor is inferred as the child's origin (its pivot) at ``frame_start``, expressed in
    both local frames. World anchor distance > ``tolerance`` -> ``MOT_JOINT_DETACHED`` fail.
    """
    scene = bpy.context.scene
    f0, f1 = _frame_range(scene, frame_start, frame_end)
    orig = scene.frame_current
    specs = []
    try:
        scene.frame_set(f0)
        dg = bpy.context.evaluated_depsgraph_get()
        for entry in joint_pairs:
            entry = tuple(entry)
            if len(entry) == 2:
                parent, child = entry
                cmw = _target_world_matrix(child, dg)
                pmw = _target_world_matrix(parent, dg)
                world = cmw.translation.copy()
                a_p = pmw.inverted() @ world
                a_c = Vector((0.0, 0.0, 0.0))
                inferred = True
            elif len(entry) == 4:
                parent, child, a_p, a_c = entry
                a_p, a_c = _vec(a_p), _vec(a_c)
                inferred = False
            else:
                raise ValueError("check_joint_integrity: entries are (parent, child) or "
                                 "(parent, child, anchor_parent_local, anchor_child_local)")
            specs.append({"parent": parent, "child": child, "a_p": a_p, "a_c": a_c,
                          "inferred": inferred, "drift": []})
        for f in range(f0, f1 + 1):
            scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            for s in specs:
                wp = _target_world_matrix(s["parent"], dg) @ s["a_p"]
                wc = _target_world_matrix(s["child"], dg) @ s["a_c"]
                s["drift"].append((wp - wc).length)
    finally:
        scene.frame_set(orig)

    fails, joints = [], []
    for s in specs:
        d = np.array(s["drift"], dtype=np.float64)
        i = int(np.argmax(d)) if d.size else 0
        bad = [f0 + k for k in range(len(d)) if d[k] > tolerance]
        rec = {"parent": _target_name(s["parent"]), "child": _target_name(s["child"]),
               "max_drift_m": round(float(d.max()) if d.size else 0.0, 6),
               "worst_frame": f0 + i, "detached_frames": bad, "anchor_inferred": s["inferred"],
               "anchor_parent_local": [round(x, 5) for x in s["a_p"]]}
        joints.append(rec)
        if bad:
            fails.append({"code": "MOT_JOINT_DETACHED", "object": rec["child"],
                          "value": rec["max_drift_m"], "limit": tolerance, "frames": bad,
                          "message": f"joint to {rec['parent']} drifts {rec['max_drift_m'] * 1000:.1f} mm "
                                     f"(worst f{rec['worst_frame']}, {len(bad)} frames)",
                          "fix": f"B.parent_at({rec['child']}, {rec['parent']}, pivot=<joint>)"})
    stats = {"frame_range": [f0, f1], "tolerance_m": tolerance, "joints": joints,
             "max_drift_m": max((j["max_drift_m"] for j in joints), default=0.0)}
    return C.make_verdict(fails, [], stats)


# ---------------------------------------------------------------------------
# 6. Ground contact & clipping (world-space BVH)
# ---------------------------------------------------------------------------

_GEOM = {"MESH", "CURVE", "SURFACE", "FONT", "META"}


def _world_geometry(obj, dg, shrink=0.0):
    """Evaluated world-space ``(verts (n,3), tris (t,3), shrunk_verts)`` or None for empties.

    ``shrink`` offsets vertices inward along their normals so resting / touching surfaces do
    not register as interpenetration (only overlap deeper than ``2*shrink`` does).
    """
    ob = obj.evaluated_get(dg)
    mw = np.array(ob.matrix_world, dtype=np.float64)
    if ob.type not in _GEOM:
        return None
    try:
        mesh = ob.to_mesh()
    except RuntimeError:
        return None
    try:
        nv = len(mesh.vertices)
        if not nv:
            return None
        co = np.empty(nv * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", co)
        co = co.reshape(nv, 3)
        mesh.calc_loop_triangles()
        nt = len(mesh.loop_triangles)
        tris = np.empty(nt * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get("vertices", tris)
        tris = tris.reshape(nt, 3)
        world = co @ mw[:3, :3].T + mw[:3, 3]
        shrunk = world
        if shrink > 0.0 and nt:
            nrm = np.empty(nv * 3, dtype=np.float64)
            mesh.vertex_normals.foreach_get("vector", nrm)
            nrm = nrm.reshape(nv, 3) @ np.linalg.inv(mw[:3, :3])   # inverse-transpose (row vecs)
            ln = np.linalg.norm(nrm, axis=1, keepdims=True)
            nrm = nrm / np.maximum(ln, 1e-12)
            shrunk = world - nrm * shrink
        return world, tris, shrunk
    finally:
        ob.to_mesh_clear()


def _bvh(verts, tris):
    if tris is None or not len(tris):
        return None
    return BVHTree.FromPolygons(verts.tolist(), tris.tolist(), all_triangles=True)


def _aabb(verts):
    return verts.min(axis=0), verts.max(axis=0)


def _aabb_hit(a, b, pad=0.0):
    return bool(np.all(a[0] <= b[1] + pad) and np.all(b[0] <= a[1] + pad))


def _pair_key(a, b):
    return tuple(sorted((a, b)))


def check_ground_contact_and_clipping(moving_objs, ground_z=0.0, static_objs=None, allow_pairs=None,
                                      frame_start=None, frame_end=None, tolerance=0.002) -> dict:
    """Per-frame floor penetration, free-floating and interpenetration audit.

    Evaluated world-space mesh vertices per frame; ``min_z < ground_z - tolerance`` ->
    ``MOT_GROUND_PENETRATION`` (fail). Unparented movers that never touch the ground or any
    other object -> ``MOT_FLOATING`` (warn). Pairs among movers and movers x statics go
    through an AABB broad phase and a world-space ``BVHTree.FromPolygons`` narrow phase
    (surfaces shrunk inward by ``tolerance`` so resting contact is not a hit) ->
    ``MOT_INTERPENETRATION`` (fail). ``allow_pairs``: iterable of ``(a, b)`` objects or names
    that may overlap (e.g. adjacent hinged links).
    """
    scene = bpy.context.scene
    f0, f1 = _frame_range(scene, frame_start, frame_end)
    moving = list(moving_objs)
    statics = [s for s in (static_objs or []) if s not in moving]
    allowed = set()
    for a, b in (allow_pairs or []):
        allowed.add(_pair_key(getattr(a, "name", a), getattr(b, "name", b)))

    orig = scene.frame_current
    rec = {o.name: {"min_clearance_m": float("inf"), "penetration_frames": [],
                    "worst_penetration_m": 0.0, "contact_frames": [], "touch_frames": []}
           for o in moving}
    hits: dict[tuple[str, str], dict] = {}
    skipped = set()
    try:
        scene.frame_set(f0)
        dg = bpy.context.evaluated_depsgraph_get()
        static_cache = []
        for s in statics:
            g = _world_geometry(s, dg, shrink=tolerance)
            if g is None:
                continue
            static_cache.append((s.name, _bvh(g[2], g[1]), _aabb(g[0])))
        for f in range(f0, f1 + 1):
            scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            cur = []
            for o in moving:
                g = _world_geometry(o, dg, shrink=tolerance)
                r = rec[o.name]
                if g is None:
                    ob = o.evaluated_get(dg)
                    corners = np.array([tuple(ob.matrix_world @ Vector(c)) for c in ob.bound_box])
                    box = _aabb(corners)
                    bvh = None
                else:
                    box = _aabb(g[0])
                    bvh = _bvh(g[2], g[1])
                clear = float(box[0][2]) - ground_z
                r["min_clearance_m"] = min(r["min_clearance_m"], clear)
                if clear < -tolerance:
                    r["penetration_frames"].append(f)
                    r["worst_penetration_m"] = min(r["worst_penetration_m"], clear)
                elif clear <= tolerance:
                    r["contact_frames"].append(f)
                cur.append((o.name, bvh, box))
            others = cur + static_cache
            for i, (na, ba, xa) in enumerate(cur):
                for j, (nb_, bb, xb) in enumerate(others):
                    if j < len(cur) and j <= i:
                        continue
                    if not _aabb_hit(xa, xb, pad=tolerance):
                        continue
                    rec[na]["touch_frames"].append(f)
                    if nb_ in rec:
                        rec[nb_]["touch_frames"].append(f)
                    pk = _pair_key(na, nb_)
                    if pk in allowed:
                        skipped.add(pk)
                        continue
                    if ba is None or bb is None:
                        continue
                    pairs = ba.overlap(bb)
                    if pairs:
                        h = hits.setdefault(pk, {"a": pk[0], "b": pk[1], "frames": [], "max_tri_pairs": 0})
                        h["frames"].append(f)
                        h["max_tri_pairs"] = max(h["max_tri_pairs"], len(pairs))
    finally:
        scene.frame_set(orig)

    fails, warns = [], []
    by_name = {o.name: o for o in moving}
    for nm, r in rec.items():
        if r["penetration_frames"]:
            fails.append({"code": "MOT_GROUND_PENETRATION", "object": nm,
                          "value": round(r["worst_penetration_m"], 5), "limit": -tolerance,
                          "frames": r["penetration_frames"],
                          "message": f"{abs(r['worst_penetration_m']) * 1000:.1f} mm below ground "
                                     f"in {len(r['penetration_frames'])} frame(s)",
                          "fix": "raise the key / clamp with B.place(obj, on='ground')"})
        o = by_name[nm]
        if o.parent is None and not r["contact_frames"] and not r["touch_frames"] \
                and not r["penetration_frames"]:
            warns.append({"code": "MOT_FLOATING", "object": nm,
                          "value": round(r["min_clearance_m"], 5), "limit": tolerance,
                          "message": f"never touches ground/anything (min clearance "
                                     f"{r['min_clearance_m'] * 1000:.1f} mm)",
                          "fix": "parent it, rest it on a support, or confirm it is airborne"})
    for pk, h in sorted(hits.items()):
        fails.append({"code": "MOT_INTERPENETRATION", "object": f"{h['a']} x {h['b']}",
                      "value": h["max_tri_pairs"], "limit": 0, "frames": h["frames"],
                      "message": f"{h['a']} intersects {h['b']} in {len(h['frames'])} frame(s) "
                                 f"(f{h['frames'][0]}..f{h['frames'][-1]})",
                      "fix": "retime/offset the move, or allow_pairs=[(a, b)] for designed contact"})
    for r in rec.values():
        r["min_clearance_m"] = round(r["min_clearance_m"], 6)
        r["worst_penetration_m"] = round(r["worst_penetration_m"], 6)
        r["touch_frames"] = sorted(set(r["touch_frames"]))
    stats = {"frame_range": [f0, f1], "ground_z": ground_z, "tolerance_m": tolerance,
             "objects": rec, "collisions": list(hits.values()),
             "allowed_pairs_skipped": [list(p) for p in sorted(skipped)]}
    return C.make_verdict(fails, warns, stats)


# ---------------------------------------------------------------------------
# 7. Filmstrip + speed sparkline
# ---------------------------------------------------------------------------

def _pick_focus(scene, f0, f1):
    cands = [o for o in scene.objects if o.type in _GEOM | {"ARMATURE", "EMPTY"}
             and (o.animation_data is not None or o.parent is not None or o.constraints)]
    if not cands:
        return None
    frames = list(range(f0, f1 + 1, max(1, (f1 - f0) // 24)))
    best, best_len = None, 0.0
    for o in cands:
        p, _ = _sample_transforms(o, frames, scene)
        length = float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum())
        if length > best_len:
            best, best_len = o, length
    return best


def _select_frames(frames, speed, num, mode):
    f0, f1 = frames[0], frames[-1]
    n = len(frames)
    num = max(2, min(int(num), n))
    even = [int(round(f0 + (f1 - f0) * k / (num - 1))) for k in range(num)]
    if mode == "EVEN" or speed is None or float(np.max(speed)) <= 1e-9:
        return sorted(set(even)), {}
    tags = {f0: "START", f1: "END"}
    chosen = [f0, f1]
    min_gap = max(1, (f1 - f0) // (num * 2))
    s = np.asarray(speed, dtype=np.float64)
    cand = []
    i_max = int(np.argmax(s))
    cand.append((float(s[i_max]) * 10.0, frames[i_max], "PEAK"))
    accel = np.abs(np.diff(s))
    if accel.size:
        i_acc = int(np.argmax(accel))
        cand.append((float(accel[i_acc]) * 8.0, frames[i_acc + 1], "POP" if accel[i_acc] > 0.5 * s.max() else "ACCEL"))
    for i in range(1, n - 1):
        if s[i] >= s[i - 1] and s[i] > s[i + 1] and s[i] > 0.2 * s.max():
            cand.append((float(s[i]), frames[i], "PEAK"))
        if s[i] <= s[i - 1] and s[i] < s[i + 1] and s.max() > 0:
            cand.append((float(s.max() - s[i]) * 0.8, frames[i], "STOP"))
    for _w, f, tag in sorted(cand, key=lambda c: -c[0]):
        if len(chosen) >= num:
            break
        if all(abs(f - c) >= min_gap for c in chosen):
            chosen.append(f)
            tags[f] = tag
    for f in even:                                   # fill with evenly spaced beats
        if len(chosen) >= num:
            break
        if all(abs(f - c) >= min_gap for c in chosen):
            chosen.append(f)
            tags.setdefault(f, "BEAT")
    for f in frames:                                 # last resort: any unused frame
        if len(chosen) >= num:
            break
        if f not in chosen:
            chosen.append(f)
            tags.setdefault(f, "BEAT")
    return sorted(chosen), tags


def _draw_line(canvas, x0, y0, x1, y1, color, width=2):
    n = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
    xs = np.rint(np.linspace(x0, x1, n)).astype(int)
    ys = np.rint(np.linspace(y0, y1, n)).astype(int)
    r = width // 2
    for dx in range(-r, width - r):
        for dy in range(-r, width - r):
            X = np.clip(xs + dx, 0, canvas.shape[1] - 1)
            Y = np.clip(ys + dy, 0, canvas.shape[0] - 1)
            canvas[Y, X, :3] = color[:3]
            canvas[Y, X, 3] = 255


def _sparkline(width, frames, speed, picked, label_scale=2):
    """Pure-numpy speed-vs-frame plot with markers at the sampled frames."""
    h = 150
    canvas = np.empty((h, width, 4), dtype=np.uint8)
    canvas[:] = (16, 17, 21, 255)
    s = np.asarray(speed, dtype=np.float64)
    smax = float(s.max()) if s.size and s.max() > 0 else 1.0
    left, right, top, bottom = 70, width - 16, 30, h - 22
    pw, ph = right - left, bottom - top
    f0, f1 = frames[0], frames[-1]
    span = max(1, f1 - f0)

    def px(f):
        return left + (f - f0) / span * pw

    def py(v):
        return bottom - (v / smax) * ph

    C.draw_rect_u8(canvas, left, bottom, pw, 1, (90, 92, 100, 255))
    C.draw_rect_u8(canvas, left, top, 1, ph, (90, 92, 100, 255))
    for frac in (0.5, 1.0):
        C.draw_rect_u8(canvas, left, int(py(frac * smax)), pw, 1, (40, 42, 50, 255))
    for f in picked:
        C.draw_rect_u8(canvas, int(px(f)), top, 2, ph, (255, 214, 10, 120))
    xs = [px(f) for f in frames]
    ys = [py(v) for v in s]
    for i in range(len(xs) - 1):
        _draw_line(canvas, xs[i], ys[i], xs[i + 1], ys[i + 1], (80, 200, 255, 255), width=2)
    for f in picked:
        i = frames.index(f)
        C.draw_rect_u8(canvas, int(xs[i]) - 3, int(ys[i]) - 3, 7, 7, (255, 214, 10, 255))
    C.draw_text_u8(canvas, f"SPEED M/S  MAX {smax:.2f}", left, 8, scale=label_scale, bg=None,
                   color=(200, 205, 215, 255))
    C.draw_text_u8(canvas, f"{smax:.2f}", 6, top - 2, scale=1, bg=None, color=(150, 155, 165, 255))
    C.draw_text_u8(canvas, "0", 6, bottom - 6, scale=1, bg=None, color=(150, 155, 165, 255))
    C.draw_text_u8(canvas, f"F{f0}", left, bottom + 6, scale=1, bg=None, color=(150, 155, 165, 255))
    tw = C.text_size(f"F{f1}", 1)[0]
    C.draw_text_u8(canvas, f"F{f1}", right - tw, bottom + 6, scale=1, bg=None, color=(150, 155, 165, 255))
    return canvas


def _render_still(scene, path):
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True, scene=scene.name)
    if not os.path.isfile(path):
        raise RuntimeError(f"render produced no file at {path}")
    return C.load_image_rgba_u8(path)


def render_motion_filmstrip(scene, output_path, num_frames=8, frame_start=None, frame_end=None,
                            focus_obj=None, select_mode="EXTREMES", quality="draft",
                            include_sparkline=True) -> dict:
    """Render a labeled motion contact sheet (+ pure-numpy speed sparkline) to PNG.

    Frame selection (``select_mode``): ``"EXTREMES"`` (start, end, speed peak, largest
    acceleration/pop, local peaks & stops, then evenly spaced beats so pops never hide
    between samples) or ``"EVEN"``. Speed comes from ``focus_obj`` (default: the scene's
    most-travelled animated object). Tiles render in this process at the ``quality`` tier of
    the scene's current engine; tile labels carry frame / tag / speed; a random 3-char view
    token is burned into the bottom-right corner. Render settings are restored afterwards.

    Returns ``{path, frames, tags, token, speeds, focus, size, render_seconds}``.
    """
    scene = scene or bpy.context.scene
    if scene.camera is None:
        raise RuntimeError("render_motion_filmstrip: scene has no active camera")
    f0, f1 = _frame_range(scene, frame_start, frame_end)
    frames = list(range(f0, f1 + 1))
    if focus_obj is None:
        focus_obj = _pick_focus(scene, f0, f1)
    speed = None
    if focus_obj is not None and len(frames) >= 2:
        pos, _ = _sample_transforms(focus_obj, frames, scene)
        fps_val = _effective_fps(scene)
        speed = np.linalg.norm(np.gradient(pos, 1.0 / fps_val, axis=0), axis=1)
    mode = str(select_mode).upper()
    if mode not in ("EXTREMES", "EVEN"):
        raise ValueError("render_motion_filmstrip: select_mode must be 'EXTREMES' or 'EVEN'")
    picked, tags = _select_frames(frames, speed, num_frames, mode)

    r = scene.render
    saved = {"filepath": r.filepath, "res": (r.resolution_x, r.resolution_y, r.resolution_percentage),
             "frame": scene.frame_current}
    if r.engine == "CYCLES":
        saved["samples"] = scene.cycles.samples
    elif r.engine == "BLENDER_EEVEE":
        saved["samples"] = scene.eevee.taa_render_samples
    C.configure_render_engine(scene, engine=r.engine, quality=quality)
    tmp = tempfile.mkdtemp(prefix="blenduh_film_")
    tiles = []
    t0 = time.time()
    try:
        for f in picked:
            scene.frame_set(f)
            tiles.append(_render_still(scene, os.path.join(tmp, f"tile_{f:05d}.png")))
    finally:
        r.filepath = saved["filepath"]
        r.resolution_x, r.resolution_y, r.resolution_percentage = saved["res"]
        if "samples" in saved:
            if r.engine == "CYCLES":
                scene.cycles.samples = saved["samples"]
            elif r.engine == "BLENDER_EEVEE":
                scene.eevee.taa_render_samples = saved["samples"]
        scene.frame_set(saved["frame"])
        for fn in os.listdir(tmp):
            os.remove(os.path.join(tmp, fn))
        os.rmdir(tmp)
    render_s = time.time() - t0

    th0, tw0 = tiles[0].shape[:2]
    tile_w = min(480, tw0)
    tile_h = int(round(th0 * tile_w / tw0))
    cols = len(tiles) if len(tiles) <= 4 else math.ceil(len(tiles) / 2)
    labels = []
    for f in picked:
        lab = f"F{f} {tags.get(f, 'BEAT')}"
        if speed is not None:
            lab += f" {speed[frames.index(f)]:.2f}M/S"
        labels.append(lab)
    focus_name = _target_name(focus_obj) if focus_obj is not None else "-"
    header = f"MOTION FILMSTRIP  {focus_name}  F{f0}-F{f1}  {_effective_fps(scene):g} FPS  {mode}"
    grid = C.compose_grid(tiles, cols=cols, tile_size=(tile_w, tile_h), labels=labels, header=header)
    sheet = grid
    if include_sparkline and speed is not None:
        spark = _sparkline(grid.shape[1], frames, speed, picked)
        sheet = np.concatenate([grid, spark], axis=0)
    token = C.generate_view_token()
    C._draw_token(sheet, token, max(3, max(2, tile_h // 240) + 2))
    path = C.save_rgba_u8_png(sheet, output_path)
    return {"path": path, "frames": picked, "tags": {int(k): v for k, v in tags.items()},
            "token": token, "focus": focus_name,
            "speeds": [round(float(speed[frames.index(f)]), 5) for f in picked] if speed is not None else [],
            "size": (int(sheet.shape[1]), int(sheet.shape[0])), "render_seconds": round(render_s, 3),
            "sparkline": bool(include_sparkline and speed is not None)}


# ---------------------------------------------------------------------------
# 8. MP4 export
# ---------------------------------------------------------------------------

def render_mp4(scene, output_path, quality="review", frame_start=None, frame_end=None,
               engine="AUTO", samples=None) -> dict:
    """Render the animation to an H.264 MP4 headless and verify the file.

    ``engine="AUTO"`` (default) renders with the scene's own engine (Cycles or EEVEE; any
    other engine -> Cycles), so the MP4 matches ``final.png`` lighting and exposure.
    ``samples=n`` overrides the ``quality`` tier's sample count.
    Sets ``image_settings.media_type = 'VIDEO'`` BEFORE ``file_format = 'FFMPEG'`` (5.x
    order), ``ffmpeg.format='MPEG4'``, ``codec='H264'``, ``constant_rate_factor='MEDIUM'``,
    no audio, RGB. Renders ``frame_start..frame_end`` (default scene range), moves the result
    to ``output_path`` if Blender named it differently, checks it exists, is non-empty and has
    an ISO-BMFF ``ftyp`` box. The engine, samples, resolution, still-image output settings,
    file path and frame range are restored in ``finally:``.

    Returns ``{path, bytes, frames, fps, engine, quality, samples, resolution, render_seconds}``.
    """
    scene = scene or bpy.context.scene
    if scene.camera is None:
        raise RuntimeError("render_mp4: scene has no active camera")
    f0, f1 = _frame_range(scene, frame_start, frame_end)
    out = os.path.abspath(os.fspath(output_path))
    if not out.lower().endswith(".mp4"):
        out += ".mp4"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if os.path.exists(out):
        os.remove(out)
    if engine is None or str(engine).upper() == "AUTO":
        engine = scene.render.engine if scene.render.engine in ("CYCLES", "BLENDER_EEVEE") else "CYCLES"

    r = scene.render
    img = r.image_settings
    saved = {"filepath": r.filepath, "range": (scene.frame_start, scene.frame_end),
             "frame": scene.frame_current, "ext": r.use_file_extension,
             "engine": r.engine, "res": (r.resolution_x, r.resolution_y, r.resolution_percentage),
             "film_transparent": r.film_transparent,
             "cycles_samples": scene.cycles.samples, "eevee_samples": scene.eevee.taa_render_samples,
             "media_type": getattr(img, "media_type", None), "file_format": img.file_format,
             "color_mode": img.color_mode, "color_depth": img.color_depth}
    produced = None
    t0 = time.time()
    try:
        info = C.configure_render_engine(scene, engine=engine, quality=quality, samples=samples)
        img.media_type = "VIDEO"                 # MUST precede file_format in 5.x
        img.file_format = "FFMPEG"
        img.color_mode = "RGB"
        ff = r.ffmpeg
        ff.format = "MPEG4"
        ff.codec = "H264"
        ff.constant_rate_factor = "MEDIUM"
        C._try_set(ff, "ffmpeg_preset", "GOOD")
        C._try_set(ff, "audio_codec", "NONE")
        C._try_set(ff, "gopsize", max(1, int(round(_effective_fps(scene)))))
        r.use_file_extension = True
        scene.frame_start, scene.frame_end = f0, f1
        r.filepath = out
        produced = r.frame_path(frame=f0)
        t0 = time.time()
        bpy.ops.render.render(animation=True, scene=scene.name)
    finally:
        render_s = time.time() - t0
        scene.frame_start, scene.frame_end = saved["range"]
        r.filepath = saved["filepath"]
        r.use_file_extension = saved["ext"]
        if saved["media_type"] is not None:  # restore still output (media_type first)
            C._try_set(img, "media_type", saved["media_type"])
        C._try_set(img, "file_format", saved["file_format"])
        C._try_set(img, "color_mode", saved["color_mode"])
        C._try_set(img, "color_depth", saved["color_depth"])
        r.engine = saved["engine"]
        r.resolution_x, r.resolution_y, r.resolution_percentage = saved["res"]
        r.film_transparent = saved["film_transparent"]
        scene.cycles.samples = saved["cycles_samples"]
        scene.eevee.taa_render_samples = saved["eevee_samples"]
        scene.frame_set(saved["frame"])
    if not os.path.isfile(out) and os.path.isfile(produced):
        os.replace(produced, out)
    if not os.path.isfile(out):
        raise RuntimeError(f"render_mp4: no video at {out} (Blender reported {produced})")
    size = os.path.getsize(out)
    if size <= 0:
        raise RuntimeError(f"render_mp4: empty video file {out}")
    with open(out, "rb") as fh:
        head = fh.read(12)
    if head[4:8] != b"ftyp":
        raise RuntimeError(f"render_mp4: {out} is not an MP4 container (header {head!r})")
    return {"path": out, "bytes": size, "frames": (f0, f1), "frame_count": f1 - f0 + 1,
            "fps": _effective_fps(scene), "engine": info["engine"], "quality": info["quality"],
            "samples": info["samples"], "resolution": tuple(info["resolution"]), "codec": "H264", "container": "MPEG4",
            "render_seconds": round(render_s, 3)}
