# Research 08 — Rigging, Armatures & Mechanical Constraints (Blender 5.3.1)

> **Scope:** articulated mechanical rigs (robot arms, desk lamps, pistons, gears, wheels, doors) and stylized/character armatures driven headlessly from `bpy`.
> **Verification runtime:** Blender **5.3.1** (build 2026-12-08), `/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup`.
> Every API name, enum value, default and behaviour marked ✓ below was **printed or measured by a probe script in 5.3.1**. Items marked ◐ are established Blender practice/docs knowledge that I did not reproduce in this session.

---

## 0. TL;DR (rules an agent must follow)

1. **Edit bones only exist in Edit Mode.** `arm.edit_bones` is empty (len 0) outside Edit Mode and `edit_bones.new()` raises `RuntimeError: Armature '…' not in edit mode, cannot add an editbone` ✓. After `mode_set('OBJECT')`, held `EditBone` references are **stale but don't raise**: `ref.name` returned `''` ✓. That garbage fails silently, so **never keep EditBone refs across a mode switch**. Read anything you need, like a pole angle, *before* you leave Edit Mode.
2. **`align_roll(v)` aims the bone's local Z axis at `v`** ✓ (`align_roll((1,0,0))` → `z_axis == (1,0,0)`). For a hinge with axis `h` on a bone with direction `d`:
   - **Z-hinge convention:** `align_roll(h)`, then lock IK/rotation on X and Y.
   - **X-hinge (Rigify-style) convention:** `align_roll(h.cross(d))`. This gave `x_axis == h` ✓.
3. **IK cannot bend a perfectly straight chain.** With a 0.0 pre-bend the tip stayed at z=2.0 while the target sat at z=1.4. With a 0.02 m pre-bend it solved exactly ✓. Always give the rest pose a slight bend toward the intended elbow or knee direction.
4. **`IK.chain_count` defaults to 0, which means the whole hierarchy up to the root.** Always set it ✓.
5. **Pole angle:** compute it from **EditBone (armature-space)** vectors with the formula in §4.2. That gave **0.0 rest-pose pop** in 4 of 4 configurations ✓. A hard-coded `-90°` is only right for one particular roll setup. In my tests −90° was exactly *wrong* (elbow flipped 180°) for one chain ✓.
6. **Don't combine a pole target with IK axis locks that forbid twist.** Use `lock_ik_x/y/z` plus `ik_min/max` for planar hinge machines, and a pole for free ball-joint limbs. A mismatched lock axis caused 0.26–0.77 m of IK error ✓ (see §4.3).
7. **IK results are not written to pose channels.** `matrix_basis` stays identity ✓. Read the evaluated `pose_bone.matrix`, or bake with `bpy.ops.nla.bake(visual_keying=True, clear_constraints=True, bake_types={'POSE'})` (✓ 0.0 drift).
8. **Rigid bone parenting moves the object.** Setting `obj.parent_bone` alone jumped a cube from z=1.1 to z=2.37 ✓, because the child is placed relative to the bone **tail**. Save `matrix_world` before parenting and restore it after ✓.
9. **Mutual DAMPED_TRACK pistons create a dependency cycle** ✓. Aim each piston part at an *unconstrained pivot helper bone* parented to the other body (§5.3).
10. **`driver_add()` / `driver_remove()` take positional arguments only** in 5.x: the signature is `driver_add(path, index=-1, /)`. `driver_add("rotation_euler", index=2)` → `TypeError: driver_add() takes no keyword arguments` ✓. `keyframe_insert(data_path=…, index=…, frame=…)` still accepts keywords ✓.
11. **Bone Collections replaced layers and bone groups.** `armature.layers` and `pose.bone_groups` raise `AttributeError` ✓. Use `arm.collections.new()`, `coll.assign(bone)`, and `bone.color.palette` / `pose_bone.color.palette` ✓.
12. **`bpy.ops.object.transform_apply()` defaults to location, rotation *and* scale all `True`** ✓. Calling it with only `scale=True` also zeroes the origin, which moved a part's pivot to the world origin in my test. Always pass all three flags explicitly.

---

## 1. Verified Blender 5.3.1 API surface

### 1.1 Armature (ID data) ✓
```
Armature: bones, edit_bones, collections, collections_all, display_type, pose_position,
          relation_line_position, axes_position, show_axes, show_names, show_bone_colors,
          show_bone_custom_shapes, use_mirror_x, is_editmode, transform()
display_type   ∈ OCTAHEDRAL | STICK | BBONE | ENVELOPE | WIRE
pose_position  ∈ POSE | REST          (REST = quick "does the rig pop?" check)
```
**Removed or absent (AttributeError ✓):** `Armature.layers`, `Pose.bone_groups`, and with them `PoseBone.bone_group`.

### 1.2 EditBone ✓ (Edit Mode only)
- **Properties:** `head`, `tail`, `roll`, `length`, `matrix`, `parent`, `use_connect`, `use_deform`, `use_inherit_rotation`, `inherit_scale`, `use_local_location`, `use_relative_parent`, `envelope_distance`, `envelope_weight`, `head_radius`, `tail_radius`, `collections`, `color`, `hide`, `hide_select`, `lock`, `select*`, `bbone_*` (segments, curve in/out, ease, handles, …).
- **Functions:** `align_roll(vector)`.
- **Python mixins:** `x_axis`, `y_axis`, `z_axis`, `vector` (all armature space).
- **Enum:** `inherit_scale` ∈ `FULL | FIX_SHEAR | ALIGNED | AVERAGE | NONE | NONE_LEGACY`.
- `use_connect = True` **snaps the child head onto the parent tail.** A head set to `(5,5,5)` moved to the parent tail ✓.
- **Zero-length bones are not deleted on exit.** A bone with `head == tail` survived as length `2.03e-06` ✓. Validate for it (§6).

### 1.3 Bone (Object/Pose-mode read-only rest data) ✓
- **Properties:** `head` and `tail` are **parent-relative**. `head_local`, `tail_local` and `matrix_local` are **armature-space**. Also `children`, `collections`, `color`, `use_deform`, ….
- **Functions:** `AxisRollFromMatrix`, `MatrixFromAxisRoll`, `convert_local_to_pose`, `evaluate_envelope`.
- ⚠️ Use `tail_local - head_local` (not `bone.vector` or `tail - head`) for armature-space directions. My validator's straight-chain check failed until I switched ✓.

### 1.4 PoseBone ✓
- **Transform channels:** `location`, `rotation_mode`, `rotation_euler`, `rotation_quaternion`, `rotation_axis_angle`, `scale`, `matrix_basis` (channels), `matrix` (armature-space, evaluated), `matrix_channel`.
- **Locks:** `lock_location`, `lock_rotation`, `lock_rotation_w`, `lock_rotations_4d`, `lock_scale`.
- **IK per-bone settings:** `lock_ik_x/y/z`, `use_ik_limit_x/y/z`, `ik_min_*`, `ik_max_*`, `ik_stiffness_*`, `ik_stretch`, `use_ik_linear_control`, `use_ik_rotation_control`, `is_in_ik_chain`.
- **Widgets:** `custom_shape`, `custom_shape_scale_xyz`, `custom_shape_translation`, `custom_shape_rotation_euler`, `custom_shape_transform`, `custom_shape_wire_width`, `use_custom_shape_bone_size`, `use_transform_at_custom_shape`, `use_transform_around_custom_shape`.
- **Other:** `color`, `hide`, `constraints`, `motion_path`, `convert_rotation_mode()`, `bbone_segment_matrix()`.
- **Default `rotation_mode` is `'QUATERNION'`** ✓. The full enum is `QUATERNION | XYZ | XZY | YXZ | YZX | ZXY | ZYX | AXIS_ANGLE`.
- **`pose_bone.location` is in bone-local space, where +Y runs along the bone** ✓. To place a control at a world position: `m = pb.matrix.copy(); m.translation = rig.matrix_world.inverted() @ world_pos; pb.matrix = m` ✓. This was exact even with a rig at scale 2 and an offset.

**Choosing a rotation mode**

| Bone kind | Use | Why |
|---|---|---|
| 1-DOF hinge, piston, door, wheel | `XYZ` Euler + `lock_rotation` on the unused axes | Readable curves; drivers read a single channel |
| Root, IK controls, free ball joints (head, neck, character spine, shoulder) | `QUATERNION` | No gimbal lock; slerp interpolation |
| Interop / user-facing turning | `AXIS_ANGLE` (rare) | — |

`pose_bone.convert_rotation_mode()` exists for switching an animated bone without a visual pop.

### 1.5 Bone Collections (4.0+ replacement for layers and groups) ✓
```python
c   = arm.collections.new("Controls")             # top-level
sub = arm.collections.new("FK", parent=c)          # nested: arm.collections lists TOP-LEVEL only,
                                                   # arm.collections_all lists every collection
c.assign(bone_or_posebone_or_editbone) -> bool     # all three accepted ✓ (EditBone in Edit Mode ✓)
c.unassign(bone) -> bool;  c.bones;  bone.collections
c.is_visible = False;  c.is_visible_effectively;  c.is_solo = True;  arm.collections.is_solo_active
arm.collections.remove(c);  arm.collections.active / active_index / active_name;  .move()
```
- `bpy.data.armatures.new()` starts with **no** collections. `bpy.ops.object.armature_add()` creates a collection named `"Bones"` and assigns its first bone to it ✓.
- **Colors:** `bone.color.palette` (edit/rest color, shared by all users of the armature data) and `pose_bone.color.palette` (per object). Palette values: `DEFAULT | THEME01..THEME20 | CUSTOM`. For a custom color: `pb.color.palette='CUSTOM'; pb.color.custom.normal=(r,g,b)` (also `.select`, `.active`). The color set on an EditBone is kept after leaving Edit Mode ✓.
- **Convention (◐ Rigify-like):**
  - Collections: `Controls` (visible), `Deform` / `DEF` (hidden), `Mechanism` / `MCH` (hidden).
  - Prefixes: `CTRL_`, `MCH-`, `DEF-`, `WGT-`.
  - Colors: IK = THEME01 (red), pole = THEME09, root = THEME04.

### 1.6 Constraint types and key properties ✓
**All `Constraint.type` values:** `CAMERA_SOLVER, FOLLOW_TRACK, OBJECT_SOLVER, COPY_LOCATION, COPY_ROTATION, COPY_SCALE, COPY_TRANSFORMS, LIMIT_DISTANCE, LIMIT_LOCATION, LIMIT_ROTATION, LIMIT_SCALE, MAINTAIN_VOLUME, TRANSFORM, TRANSFORM_CACHE, CLAMP_TO, DAMPED_TRACK, IK, LOCKED_TRACK, SPLINE_IK, STRETCH_TO, TRACK_TO, ACTION, ARMATURE, CHILD_OF, FLOOR, FOLLOW_PATH, GEOMETRY_ATTRIBUTE, PIVOT, SHRINKWRAP`. `GEOMETRY_ATTRIBUTE` is new compared with the 4.x lists.

**Common base properties:** `influence`, `mute`, `enabled`, `is_valid`, `owner_space`, `target_space`, `space_object`, `space_subtarget`, `error_location`, `error_rotation`.

| Constraint (RNA class) | Properties that matter (5.3.1) | Defaults / notes |
|---|---|---|
| `IK` (`KinematicConstraint`) | `target`, `subtarget`, `pole_target`, `pole_subtarget`, `pole_angle`, `chain_count`, `use_tail`, `use_stretch`, `iterations`, `weight`, `orient_weight`, `use_location`, `use_rotation`, `ik_type` ∈ `COPY_POSE\|DISTANCE`, `reference_axis` ∈ `BONE\|TARGET` | `chain_count=0` (whole hierarchy!), `iterations=500`, `use_tail=True`, `use_stretch=True` (but `pose_bone.ik_stretch=0` so no stretch happens) |
| `DAMPED_TRACK` | `target`, `subtarget`, `track_axis` ∈ `TRACK_X\|Y\|Z\|NEGATIVE_X\|NEGATIVE_Y\|NEGATIVE_Z`, `head_tail`, `use_bbone_shape` | Aims the axis at the target bone's **head** (`head_tail=0`) |
| `LOCKED_TRACK` | `track_axis`, `lock_axis` ∈ `LOCK_X\|Y\|Z` | Turntable/yaw: `lock_axis='LOCK_Y'`, `track_axis='TRACK_Z'` ✓ |
| `TRACK_TO` | `track_axis`, `up_axis` ∈ `UP_X\|Y\|Z`, `use_target_z` | — |
| `COPY_ROTATION` | `use_x/y/z`, `invert_*`, `euler_order` (incl. `AUTO`), `mix_mode` ∈ `REPLACE\|ADD\|BEFORE\|AFTER\|OFFSET` | — |
| `COPY_TRANSFORMS` | `mix_mode` ∈ `REPLACE\|BEFORE_FULL\|BEFORE\|BEFORE_SPLIT\|AFTER_FULL\|AFTER\|AFTER_SPLIT`, `remove_target_shear` | IK/FK snapping chains |
| `LIMIT_ROTATION` | `use_limit_x/y/z`, `min_*`, `max_*`, `euler_order`, `use_transform_limit`, **`use_legacy_behavior`** | Set `owner_space='LOCAL'` for joints. `use_legacy_behavior=False` by default |
| `LIMIT_LOCATION` | `use_min_x…use_max_z`, `min_*`, `max_*`, `use_transform_limit` | Piston stroke / slider clamp |
| `STRETCH_TO` | `rest_length` (0 = auto), `bulge*`, `volume` ∈ `VOLUME_XZX\|VOLUME_X\|VOLUME_Z\|NO_VOLUME`, `keep_axis` ∈ `PLANE_X\|PLANE_Z\|SWING_Y` | Springs and cables: use `NO_VOLUME` for metal |
| `CHILD_OF` | `inverse_matrix`, `set_inverse_pending`, `use_location/rotation/scale_*` | Prop pick-up/hand-off |
| `ARMATURE` (constraint) | `targets`, `use_deform_preserve_volume`, `use_bone_envelopes`, `use_current_location` | Multi-parent switching |
| `SPLINE_IK` | `chain_count`, `use_curve_radius`, `use_even_divisions`, `y_scale_mode`, `xz_scale_mode`, `joint_bindings` | Cables, tails, hoses |
| `TRANSFORM` | `map_from`/`map_to` ∈ `LOCATION\|ROTATION\|SCALE`, `from_min_x(_rot/_scale)…`, `from_rotation_mode` (incl. `SWING_TWIST_X/Y/Z`), `mix_mode*` | Driver-free gear/linkage mapping |

- **Object-level constraints work the same way.** A door pivot Empty with `LIMIT_ROTATION` (`max_z = 110°`) and a 150° channel evaluated to exactly 110.0° ✓. The channel value stays 150, so clamps never show in `rotation_euler`. Read `matrix_world`.
- **Constraint stack order** is evaluation order. Put Limit constraints *after* aim/track constraints.

### 1.7 IK solver settings ✓
- `rig.pose.ik_solver` ∈ `LEGACY | ITASC`. LEGACY is standard and was used in every test here.
- Per bone: `lock_ik_*`, `use_ik_limit_*` with `ik_min_*` / `ik_max_*` (radians), `ik_stiffness_*`, `ik_stretch`.
- **IK ignores `LIMIT_ROTATION` constraints while solving.** Use the per-bone `ik_min/max` fields ◐. In my test, wrong-direction `ik_min/max` values on the forearm made the solver miss the target by 0.2–0.46 m ✓. The IK limits are respected, and their sign matters.

### 1.8 Drivers ✓
```
obj.driver_add(path, index=-1, /)  -> FCurve | list[FCurve]     # POSITIONAL ONLY
obj.driver_remove(path, index=-1, /)
Driver:          type ∈ AVERAGE | SUM | SCRIPTED | MIN | MAX ; expression ; variables ;
                 use_self ; is_valid ; is_simple_expression
DriverVariable:  type ∈ SINGLE_PROP | TRANSFORMS | ROTATION_DIFF | LOC_DIFF | CONTEXT_PROP ;
                 name ; targets ; is_name_valid
DriverTarget:    id ; id_type ; data_path ; bone_target ;
                 transform_type ∈ LOC_X..Z | ROT_X..Z | ROT_W | SCALE_X..Z | SCALE_AVG ;
                 transform_space ∈ WORLD_SPACE | TRANSFORM_SPACE | LOCAL_SPACE ;
                 rotation_mode ∈ AUTO | XYZ.. | QUATERNION | SWING_TWIST_X/Y/Z ;
                 context_property ∈ ACTIVE_SCENE | ACTIVE_VIEW_LAYER ;
                 use_fallback_value ; fallback_value ; is_fallback_used
FCurve.extrapolation ∈ CONSTANT | LINEAR
```
- A new driver F-curve has **0 modifiers** in 5.3.1 ✓. There is no Generator to strip.
- **Simple expressions run without Python.** `sin(var)*2 + max(0,var)` and `-r*12/24` reported `is_simple_expression=True` and evaluated under `--factory-startup`, which has auto-exec **off** ✓. `frame*0.1` also works ✓.
- **Non-simple expressions are blocked without auto-exec.** `__import__(…)` printed `BPY_driver_exec: restricted access disallows name '__import__'` and set `is_valid=False` ✓. Keep driver expressions *simple*: arithmetic, `sin`/`cos`/`min`/`max`/`clamp`-style built-ins, and `frame`. Your rig then works in any untrusted or factory context.
- ⚠️ **`TRANSFORMS` + `LOCAL_SPACE` on an *object* returned garbage in 5.3.1** ✓. For an unparented Empty rotated 0/45/90/170/190°, `ROT_Z` read 0, 0, 0, 0, 360. With `rotation_mode=XYZ` it read all zeros. `TRANSFORM_SPACE` and `WORLD_SPACE` read correctly.
  - On **pose bones**, `LOCAL_SPACE` read correctly: 0/45/90/170/190 ✓.
  - **Rule:** for object → object drivers use `SINGLE_PROP` with `data_path="rotation_euler[2]"`. It is raw, unwrapped and counts multiple turns: 400° in gives 400°. Use `TRANSFORMS`/`LOCAL_SPACE` only with `bone_target`.
- `TRANSFORMS` in WORLD/TRANSFORM space also followed past 180°: 190° and 400° gave the proportional output ✓. `SINGLE_PROP` is still the most predictable option for gears and wheels.

### 1.9 Skinning ✓
```
Object.parent_type ∈ OBJECT | ARMATURE | LATTICE | VERTEX | VERTEX_3 | BONE
ArmatureModifier: object, use_vertex_groups (True), use_bone_envelopes (False),
                  use_deform_preserve_volume (False), use_multi_modifier,
                  vertex_group, invert_vertex_group
```
`bpy.ops.object.parent_set(type=…)` works headless. Select the mesh(es) and the rig, and make the **rig active**.

| type | Result on test meshes ✓ |
|---|---|
| `ARMATURE_AUTO` (bone heat) | 2912-vert tube: 0.036 s, groups only for **deform** bones, weight sums 0.993–1.0, **0 unweighted**. Overlapping joined cubes: 0/16 unweighted |
| `ARMATURE_ENVELOPE` | Overlapping cubes: 2/16 verts unweighted |
| `ARMATURE_NAME` | Empty groups: 16/16 unweighted (you fill the weights yourself) |
| `BONE` (+ `keep_transform=True`, with `arm.bones.active` set) | Rigid parenting; the object stays in place |

- Non-deform bones (`use_deform=False`) get **no** vertex group from `ARMATURE_AUTO` ✓.
- Vertex groups named after non-deform bones are ignored by the modifier ◐.
- Heat weighting can fail with "Bone Heat Weighting: failed to find solution for one or more bones" on non-manifold, duplicated or tiny-scale meshes ◐. I did not reproduce this with overlapping cubes. If it happens, check `unweighted > 0` (validator §6), merge by distance, or scale the model up and back down.

---

## 2. Mechanical vs character: which binding

| Situation | Binding | Why |
|---|---|---|
| Hard-surface parts (robot links, lamp arms, pistons, door slabs, wheels) | **Rigid bone parenting**: `parent_type='BONE'`, one object per link | No weights or deformation; zero cost; crisp mechanical motion |
| One mesh that must bend (cable, hose, rubber boot, character, stylized creature) | **Armature modifier + vertex groups**: `ARMATURE_AUTO`, then validate | Smooth deformation |
| Hard parts inside one joined mesh | Armature modifier + **procedural 1.0 weights per part** (`vg.add(indices, 1.0, 'REPLACE')`, one group per bone) | Rigid result without splitting the mesh |
| Volume-sensitive joints (character elbows/knees) | `ArmatureModifier.use_deform_preserve_volume=True` (dual quaternion) ◐ | Avoids candy-wrapper collapse |

**Rigid parenting pattern (✓ keeps the world transform):**
```python
def attach_rigid(obj, rig, bone_name):
    mw = obj.matrix_world.copy()
    obj.parent = rig; obj.parent_type = 'BONE'; obj.parent_bone = bone_name
    obj.matrix_world = mw     # without this the object jumps (bone-TAIL-relative space)
```
Procedural skin parenting: `me.parent = rig; me.matrix_parent_inverse = rig.matrix_world.inverted()`, plus an `ARMATURE` modifier with `mod.object = rig`.

---

## 3. Context and mode handling headless ✓
- `bpy.ops.object.mode_set()` needs an **active object**. With none, it raises `Operator bpy.ops.object.mode_set.poll() Context missing active object` ✓. Set `bpy.context.view_layer.objects.active = rig` first.
- `with bpy.context.temp_override(active_object=rig, object=rig, selected_objects=[rig]): bpy.ops.object.mode_set(mode='EDIT')` works ✓.
- `mode_set(mode='POSE')` works headless ✓ (`bpy.context.mode == 'POSE'`). Constraints, drivers and pose channels need **no** Pose Mode: set `rig.pose.bones[...]` from Object Mode ✓.
- After changing pose channels, call `bpy.context.view_layer.update()` (or `scene.frame_set(f)` for animation) before reading `pose_bone.matrix`, `head` or `tail` ✓.
- **Bake IK → FK keys ✓:** enter Pose Mode, `bpy.ops.pose.select_all(action='SELECT')`, then `bpy.ops.nla.bake(frame_start=1, frame_end=N, only_selected=True, visual_keying=True, clear_constraints=True, bake_types={'POSE'})`.
  - Constraints were removed and the tip drift was **0.0**.
  - Keys went into the 5.x slotted action. Read them with `bpy_extras.anim_utils.action_get_channelbag_for_slot(action, rig.animation_data.action_slot).fcurves`: 30 F-curves for 3 bones.
- `rig.data.pose_position = 'REST'` shows the rest pose without clearing the pose ✓.
- **Apply transforms on an armature in REST pose.** Clear the pose first (`pb.matrix_basis = Matrix.Identity(4)`), then `transform_apply(location=False, rotation=True, scale=True)`. This bakes scale into the bones: `tail_local (0,0,2)` became `(0,0,4)` at scale 2, and `scale` reset to 1 ✓.

---

## 4. Mechanical IK arm

### 4.1 Design recipe (verified by the template below)
1. **Bones**
   - `root` (non-deform placement control, QUATERNION).
   - `turntable` (yaw).
   - `upper` → `fore` (connected, **pre-bent** about 3–5° toward the desired elbow side).
   - `wrist`.
   - `CTRL_ik` and `CTRL_pole` (non-deform, parented to `root`, **never** to the chain).
2. **Roll:** call `align_roll(hinge_axis)` on every hinge bone so the hinge is local **Z**.
3. **IK** on `fore` with `chain_count=2`. Lock IK X and Y on the hinges, and use `use_ik_limit_z` with signed `ik_min_z`/`ik_max_z`.
4. **Yaw:** a `LOCKED_TRACK` on the turntable (`lock_axis='LOCK_Y'`, `track_axis='TRACK_Z'`, roll aligned so bone Z faces the arm) turns the arm plane toward the target. This is the mechanical alternative to a pole.
5. **End effector:** `COPY_ROTATION` from `CTRL_ik` drives the wrist.
6. **Organization:** bone collections `Controls`/`Deform`, colored controls, and rigid-parented mesh parts.

**Measured results ✓**
- Rest pop 0.0.
- IK error **0.0** at world target (0.5, 0.5, 0.7), both with `use_pole=False` and with `use_pole=True`.
- Across 5 targets (including behind the base, reaching up, reaching down): error 0.0 for the Z-hinge locks, with or without a pole.
- The rigid forearm part's centre stayed 0.0038 m from the forearm axis. That is the part's own modelled offset, so it follows the bone exactly.

### 4.2 Pole angle (EditBone formula) ✓
```python
def signed_angle(a, b, n):
    ang = a.angle(b)
    return -ang if a.cross(b).angle(n) < 1 else ang

def ik_pole_angle(base_eb, ik_eb, pole_head):     # EditBones, call BEFORE leaving Edit Mode
    pole_normal = (ik_eb.tail - base_eb.head).cross(pole_head - base_eb.head)
    proj = pole_normal.cross(base_eb.tail - base_eb.head)
    return signed_angle(base_eb.x_axis, proj, base_eb.tail - base_eb.head)
```
- **Measured ✓:** across rolls `(-1,0,0)`, `(0,0,1)`, `(1,0,0)` with an off-plane pole, and the default roll with an arbitrary pole, the formula returned −180°, −90°, 51.3° and 142.4°. Every case had **0.0 elbow pop**.
- With `Bone` (rest) data the formula gives wrong answers, because `Bone.tail` is parent-relative. Use `head_local`/`tail_local`, or simply EditBones.
- A numeric fallback also works: sweep `pole_angle` over −180..180 and minimize the elbow's deviation from the pole plane. It agreed with the formula.

### 4.3 Flipped elbows: what I measured
| Setup | Result |
|---|---|
| Straight chain, no pre-bend | IK does nothing: tip stuck at the rest position ✓ |
| Pole angle −90° on a chain whose correct angle is +90° | Elbow points 180° away from the pole ✓ |
| `lock_ik_y/z` (hinge assumed on X) while `align_roll` put the hinge on Z | Upper arm frozen, 0.26–0.77 m error ✓ |
| Pole + axis locks that allow the needed DOF | 0.0 error ✓ |
| Target bone parented *into* the IK chain | **Dependency cycle** (validator found `a -> CTRL_t -> a`) ✓ |

### 4.4 Template: `build_robot_arm()` (verified, 5.3.1)
```python
import bpy, math
from mathutils import Vector, Matrix

def reset_scene():
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)

def ensure_object_mode():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

def signed_angle(a, b, n):
    ang = a.angle(b)
    return -ang if a.cross(b).angle(n) < 1 else ang

def ik_pole_angle(base_eb, ik_eb, pole_head):
    """Compute IK pole_angle from EditBones (armature space) so rest pose does not pop."""
    pole_normal = (ik_eb.tail - base_eb.head).cross(pole_head - base_eb.head)
    proj = pole_normal.cross(base_eb.tail - base_eb.head)
    return signed_angle(base_eb.x_axis, proj, base_eb.tail - base_eb.head)

def build_robot_arm(name="RobotArm", origin=(0, 0, 0), use_pole=False):
    sc, vl = bpy.context.scene, bpy.context.view_layer
    ensure_object_mode()
    arm = bpy.data.armatures.new(name + "_Data")
    rig = bpy.data.objects.new(name, arm)
    sc.collection.objects.link(rig)
    rig.location = origin
    arm.display_type = 'OCTAHEDRAL'
    rig.show_in_front = True
    vl.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm.edit_bones
    def bone(n, h, t, parent=None, connect=False, deform=True, roll_to=None):
        b = eb.new(n); b.head = h; b.tail = t
        if parent: b.parent = eb[parent]; b.use_connect = connect
        b.use_deform = deform
        if roll_to is not None: b.align_roll(Vector(roll_to))
        return b
    # Chain lives in the YZ plane; world X is the hinge axis. align_roll(v) aims bone-local Z at v.
    root = bone("root", (0, 0, 0), (0, -0.4, 0), deform=False)          # master/placement control
    bone("turntable", (0, 0, 0), (0, 0, 0.25), "root", roll_to=(0, 1, 0))  # bone Z faces +Y (toward the arm)
    up = bone("upper", (0, 0, 0.25), (0, 0.06, 1.0), "turntable", True, roll_to=(1, 0, 0))  # pre-bend toward +Y!
    fo = bone("fore", (0, 0.06, 1.0), (0, 0.75, 1.15), "upper", True, roll_to=(1, 0, 0))
    bone("wrist", (0, 0.75, 1.15), (0, 0.9, 1.15), "fore", True, roll_to=(0, 0, 1))
    tgt = bone("CTRL_ik", (0, 0.75, 1.15), (0, 0.9, 1.15), "root", deform=False, roll_to=(0, 0, 1))
    pole = bone("CTRL_pole", (0, 0.4, 1.9), (0, 0.4, 2.05), "root", deform=False)
    pole_angle = ik_pole_angle(up, fo, pole.head)
    bpy.ops.object.mode_set(mode='OBJECT')          # EditBone refs are now INVALID - don't touch them

    pb = rig.pose.bones
    for p in pb: p.rotation_mode = 'XYZ'              # mechanical joints: readable single-axis Euler
    for n in ("root", "CTRL_ik"): pb[n].rotation_mode = 'QUATERNION'   # free controls: no gimbal lock

    # Turntable: yaw only (bone-local Y = along bone = world Z here)
    pb["turntable"].lock_rotation = (True, False, True)
    # IK on fore, chain_count=2 (fore+upper). chain_count=0 would walk up to the ROOT bone!
    ik = pb["fore"].constraints.new('IK')
    ik.target, ik.subtarget = rig, "CTRL_ik"
    if use_pole:   # planar hinge chains with a yaw turntable don't need one; free (ball) chains do
        ik.pole_target, ik.pole_subtarget = rig, "CTRL_pole"
        ik.pole_angle = pole_angle
    ik.chain_count = 2
    ik.use_stretch = False
    # Hinge joints: align_roll((1,0,0)) made each bone's LOCAL Z == world +X (the hinge axis),
    # so IK may only rotate about local Z.  (align_roll(v) aims the bone's local Z at v.)
    for n in ("upper", "fore"):
        p = pb[n]
        p.lock_ik_x = True; p.lock_ik_y = True; p.lock_ik_z = False
        p.use_ik_limit_z = True
        p.lock_rotation = (True, True, False)          # FK animators get the same single DOF
    pb["upper"].ik_min_z, pb["upper"].ik_max_z = math.radians(-100), math.radians(100)
    pb["fore"].ik_min_z, pb["fore"].ik_max_z = math.radians(-150), math.radians(5)
    # Wrist follows control orientation
    cr = pb["wrist"].constraints.new('COPY_ROTATION')
    cr.target, cr.subtarget = rig, "CTRL_ik"
    # Turntable aims at IK target (yaw only) so the arm plane follows the target
    lt = pb["turntable"].constraints.new('LOCKED_TRACK')
    lt.target, lt.subtarget = rig, "CTRL_ik"
    lt.lock_axis = 'LOCK_Y'; lt.track_axis = 'TRACK_Z'   # spin about own Y (world Z), aim bone Z at target
    # Bone collections + colours (Blender 4.0+ API; armature.layers / bone_groups are GONE)
    ctrl = arm.collections.new("Controls"); dfm = arm.collections.new("Deform")
    for n in ("root", "CTRL_ik", "CTRL_pole"): ctrl.assign(arm.bones[n])
    for n in ("turntable", "upper", "fore", "wrist"): dfm.assign(arm.bones[n])
    for n, pal in (("CTRL_ik", 'THEME01'), ("CTRL_pole", 'THEME09'), ("root", 'THEME04')):
        pb[n].color.palette = pal
    return rig

def attach_rigid(obj, rig, bone_name):
    """Rigid (bone) parenting that keeps the object's current world transform."""
    mw = obj.matrix_world.copy()
    obj.parent = rig; obj.parent_type = 'BONE'; obj.parent_bone = bone_name
    obj.matrix_world = mw          # cancels the bone-tail offset; do NOT rely on matrix_parent_inverse

if __name__ == "__main__":
    reset_scene()
    import sys
    rig = build_robot_arm(use_pole="--pole" in sys.argv)
    vl = bpy.context.view_layer; vl.update()
    pb = rig.pose.bones
    rest_tip = rig.matrix_world @ rig.data.bones["fore"].tail_local     # true edit-mode rest
    # Mesh parts
    parts = {}
    for bn, (loc, size) in {"upper": ((0, 0.03, 0.62), (0.12, 0.12, 0.75)),
                            "fore": ((0, 0.4, 1.07), (0.1, 0.7, 0.1))}.items():
        bpy.ops.mesh.primitive_cube_add(size=1, location=loc); o = bpy.context.active_object
        o.scale = size
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)  # defaults are ALL True!
        attach_rigid(o, rig, bn); parts[bn] = o
    vl.update()
    print("rest pop:", round((rig.matrix_world @ pb["fore"].tail - rest_tip).length, 5))
    print("part kept transform:", [round(x, 3) for x in parts["fore"].matrix_world.translation])
    # Move the IK target in WORLD space
    want = Vector((0.5, 0.5, 0.7))
    m = pb["CTRL_ik"].matrix.copy(); m.translation = rig.matrix_world.inverted() @ want
    pb["CTRL_ik"].matrix = m; vl.update()
    tip = rig.matrix_world @ pb["fore"].tail
    print("tip", [round(x, 3) for x in tip], "target", list(want), "err", round((tip - want).length, 4))
    # NOTE: IK results are NOT written into pose channels - matrix_basis stays identity:
    print("upper matrix_basis euler (IK not baked)", [round(math.degrees(a), 1) for a in pb["upper"].matrix_basis.to_euler()])
    print("fore part follows:", [round(x, 3) for x in parts["fore"].matrix_world.translation])
    # Expected: fore part centre lies on segment elbow->tip
    el = rig.matrix_world @ pb["fore"].head
    c = parts["fore"].matrix_world.translation
    print("fore part centre distance to forearm axis:", round(((c - el).cross((tip - el).normalized())).length, 4))
    print("collections", {c.name: [b.name for b in c.bones] for c in rig.data.collections_all})
```

---

## 5. Articulated lamp, pistons, gears, wheels, doors

### 5.1 Desk lamp (verified)
- **Structure:** a `base_yaw` turntable (LOCKED_TRACK to the head control), a 2-bone hinge IK for `arm_lower`/`arm_upper`, and a `head` with `DAMPED_TRACK` (+Y) to `CTRL_aim` followed by a LOCAL `LIMIT_ROTATION`.
- **Spring:** the `spring` bone sits on the base and uses `STRETCH_TO` (`NO_VOLUME`) to a helper bone on the upper arm.
- **Measured ✓** at frames 1/24/36/48 of a keyed `CTRL_head` animation:
  - Spring gap 0.0000.
  - Head aim error 0.00°.
  - Rest pop 0.0.
  - The head joint tracks its control until the target is out of reach. Frame 48 asked for 0.967 m but the chain is 0.914 m, so the arm clamped at full extension.
- **Animation storage:** keys landed in action `LampRigAction`, slot `OBLampRig`, 1 layer (5.x slotted actions).
- **Note:** because the head aims at `CTRL_aim`, the head already rotates in the rest pose. Place `CTRL_aim` on the head's rest axis if you want no rest-pose offset.
```python
import bpy, math
from mathutils import Vector

def build_desk_lamp(name="LampRig"):
    """Base yaw -> lower arm -> upper arm (2-bone hinge IK) -> head that aims at a light target.
    Spring/piston bones stay attached with DAMPED_TRACK + STRETCH_TO."""
    sc, vl = bpy.context.scene, bpy.context.view_layer
    arm = bpy.data.armatures.new(name + "_Data"); rig = bpy.data.objects.new(name, arm)
    sc.collection.objects.link(rig); vl.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT'); eb = arm.edit_bones
    X = Vector((1, 0, 0))   # hinge axis for every pitch joint
    def bone(n, h, t, parent=None, connect=False, deform=True, roll=X):
        b = eb.new(n); b.head = h; b.tail = t; b.use_deform = deform
        if parent: b.parent = eb[parent]; b.use_connect = connect
        b.align_roll(roll); return b
    bone("root", (0, 0, 0), (0, -0.3, 0), deform=False, roll=Vector((0, 0, 1)))
    bone("base_yaw", (0, 0, 0), (0, 0, 0.08), "root", roll=Vector((0, 1, 0)))
    bone("arm_lower", (0, 0, 0.08), (0, 0.12, 0.55), "base_yaw", True)     # pre-bent zig-zag
    bone("arm_upper", (0, 0.12, 0.55), (0, 0.5, 0.75), "arm_lower", True)
    bone("head", (0, 0.5, 0.75), (0, 0.62, 0.62), "arm_upper", True)
    bone("CTRL_head", (0, 0.5, 0.75), (0, 0.5, 0.9), "root", deform=False, roll=Vector((0, 1, 0)))
    bone("CTRL_aim", (0, 0.9, 0.0), (0, 0.9, 0.1), "root", deform=False, roll=Vector((0, 1, 0)))
    # spring: anchored on base_yaw, stretches to a point on arm_upper
    bone("spring_anchor", (0, -0.05, 0.12), (0, -0.05, 0.16), "base_yaw", deform=False)
    bone("spring", (0, -0.05, 0.12), (0, 0.2, 0.6), "base_yaw")
    bone("spring_end", (0, 0.2, 0.6), (0, 0.24, 0.62), "arm_upper", deform=False)
    bpy.ops.object.mode_set(mode='OBJECT')

    pb = rig.pose.bones
    for p in pb: p.rotation_mode = 'XYZ'
    pb["root"].rotation_mode = 'QUATERNION'           # free placement control: no gimbal lock
    pb["base_yaw"].lock_rotation = (True, False, True)          # spin about bone Y (world Z)
    for n in ("arm_lower", "arm_upper", "head"):
        pb[n].lock_rotation = (True, True, False)                # hinge on local Z (== world X)
        pb[n].lock_ik_x = pb[n].lock_ik_y = True
    ik = pb["arm_upper"].constraints.new('IK')
    ik.target, ik.subtarget, ik.chain_count = rig, "CTRL_head", 2
    yaw = pb["base_yaw"].constraints.new('LOCKED_TRACK')       # base turns toward the head control
    yaw.target, yaw.subtarget, yaw.lock_axis, yaw.track_axis = rig, "CTRL_head", 'LOCK_Y', 'TRACK_Z'
    aim = pb["head"].constraints.new('DAMPED_TRACK')            # shade points (bone +Y) at CTRL_aim
    aim.target, aim.subtarget, aim.track_axis = rig, "CTRL_aim", 'TRACK_Y'
    lim = pb["head"].constraints.new('LIMIT_ROTATION')          # constraint stack order matters: after the aim
    lim.owner_space = 'LOCAL'; lim.use_limit_x = True; lim.min_x = math.radians(-70); lim.max_x = math.radians(70)
    st = pb["spring"].constraints.new('STRETCH_TO')
    st.target, st.subtarget, st.volume = rig, "spring_end", 'NO_VOLUME'
    st.rest_length = 0                                        # 0 = use current rest length
    ctrl = arm.collections.new("Controls"); mech = arm.collections.new("Mechanics")
    for n in ("root", "CTRL_head", "CTRL_aim"): ctrl.assign(arm.bones[n])
    for n in ("spring_anchor", "spring_end"): mech.assign(arm.bones[n])
    dfm = arm.collections.new("Deform")
    for n in ("base_yaw", "arm_lower", "arm_upper", "head", "spring"): dfm.assign(arm.bones[n])
    mech.is_visible = False
    pb["CTRL_head"].color.palette = 'THEME01'; pb["CTRL_aim"].color.palette = 'THEME03'
    return rig

if __name__ == "__main__":
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    rig = build_desk_lamp(); vl = bpy.context.view_layer; vl.update(); pb = rig.pose.bones; B = rig.data.bones
    print("rest pop", max(round((pb[n].tail - B[n].tail_local).length, 4) for n in ("arm_lower","arm_upper","spring")),
          "| head now aims (rest pose rotates head toward CTRL_aim):", [round(x,3) for x in pb["head"].tail])
    sc = bpy.context.scene
    keys = {1: (0, 0.5, 0.75), 24: (0.3, 0.35, 0.55), 48: (-0.2, 0.55, 0.85)}
    for f, loc in keys.items():
        m = pb["CTRL_head"].matrix.copy(); m.translation = Vector(loc); pb["CTRL_head"].matrix = m
        vl.update()
        pb["CTRL_head"].keyframe_insert("location", frame=f)
    for f in (1, 24, 36, 48):
        sc.frame_set(f)
        hd = rig.matrix_world @ pb["arm_upper"].tail
        sp_err = (pb["spring"].tail - pb["spring_end"].head).length
        aim_dir = (pb["head"].tail - pb["head"].head).normalized()
        to_aim = (pb["CTRL_aim"].head - pb["head"].head).normalized()
        print(f"f{f}: head joint {[round(x,3) for x in hd]} spring gap {sp_err:.4f} aim err deg {math.degrees(aim_dir.angle(to_aim)):.2f}")
    act = rig.animation_data.action
    print("action", act.name, "slots", [s.identifier for s in act.slots], "layers", len(act.layers))
```

### 5.2 Gears, wheels and doors: driver and constraint recipes (verified)
| Mechanism | Recipe | Measured ✓ |
|---|---|---|
| Gear pair (12T drives 24T) | `driver_add("rotation_euler", 2)`, SCRIPTED `-r * 12 / 24`, `r` = SINGLE_PROP `rotation_euler[2]` | 10°→−5°, 20°→−10°, −30°→+15° |
| Wheel roll from travel | Wheel parented to the car; driver `-x / R` from the car's `location[1]` | y=1.1, R=0.35 → −180.1°; y=2.2 → −360.1° (exact) |
| Gear from a bone | `type='SUM'`, one TRANSFORMS var with `bone_target`, `ROT_Z`, `LOCAL_SPACE` | Matched the bone 1:1 |
| Door / hatch | Empty or bone pivot at the hinge edge, `XYZ` rotation, `LIMIT_ROTATION` (`min_z=0`, `max_z=110°`) | A 150° channel evaluated as 110° |
| Slider / piston stroke | `LIMIT_LOCATION` with `use_min_y` / `use_max_y` (bone-local Y = along the bone) | ◐ (API verified, behaviour not measured) |
| No-driver linkage | `TRANSFORM` constraint `map_from='ROTATION'` → `map_to='LOCATION'` | ◐ (API verified) |

### 5.3 Piston between two moving bodies (verified, cycle-free)
- **Wrong (✓ reproduced):** `housing` DAMPED_TRACK → `rod`, and `rod` DAMPED_TRACK → `housing`. Blender prints `WARNING Dependency cycle detected: OBBoom/piston_housing/BONE_CONSTRAINTS() depends on OBBoom/piston_rod/BONE_DONE() via 'Damped Track' …`, and the housing came out misaligned by **2.9–20°**.
- **Right:** add `pivot_housing` (child of the chassis, at the housing head) and `pivot_rod` (child of the boom, at the rod head). Neither has constraints. Each piston part damped-tracks the *other* body's pivot.
- **Measured over boom −50..40° (clamped by LIMIT_ROTATION to −35..25) ✓:** misalignment **0.00°** for both parts, no cycle warnings, and pivot distance varying 1.119–1.204 m (the stroke).
```python
import bpy, math
from mathutils import Vector

def add_driver(owner, path, index, expr, variables, dtype='SCRIPTED'):
    """variables: list of dicts {name, type, id, data_path | bone_target/transform_type/transform_space}.
    NOTE: driver_add/driver_remove take POSITIONAL args only in 5.x: driver_add(path, index)."""
    fc = owner.driver_add(path, index) if index >= 0 else owner.driver_add(path)
    d = fc.driver; d.type = dtype
    for v in list(d.variables): d.variables.remove(v)
    for spec in variables:
        v = d.variables.new(); v.name = spec["name"]; v.type = spec.get("type", 'SINGLE_PROP')
        t = v.targets[0]; t.id = spec["id"]
        if v.type == 'SINGLE_PROP': t.data_path = spec["data_path"]
        else:
            t.bone_target = spec.get("bone_target", "")
            t.transform_type = spec["transform_type"]; t.transform_space = spec.get("transform_space", 'LOCAL_SPACE')
    if dtype == 'SCRIPTED': d.expression = expr
    # (5.3.1: new driver F-curves have no modifiers; older versions added a Generator)
    return fc

def build_piston_boom(name="Boom"):
    sc, vl = bpy.context.scene, bpy.context.view_layer
    arm = bpy.data.armatures.new(name + "_Data"); rig = bpy.data.objects.new(name, arm)
    sc.collection.objects.link(rig); vl.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT'); eb = arm.edit_bones
    def bone(n, h, t, parent=None, deform=True):
        b = eb.new(n); b.head = h; b.tail = t; b.use_deform = deform
        if parent: b.parent = eb[parent]
        b.align_roll(Vector((1, 0, 0))); return b
    bone("chassis", (0, 0, 0), (0, 0.6, 0))
    bone("boom", (0, 0.6, 0.2), (0, 1.8, 0.9), "chassis")
    # Piston: housing pivots on chassis, rod pivots on boom; each aims at the other's pivot
    bone("piston_housing", (0, 0.1, 0.1), (0, 0.6, 0.35), "chassis")
    bone("piston_rod", (0, 1.2, 0.55), (0, 0.7, 0.4), "boom")
    # Unconstrained pivot helpers break the housing<->rod dependency cycle
    bone("pivot_housing", (0, 0.1, 0.1), (0, 0.1, 0.2), "chassis", deform=False)
    bone("pivot_rod", (0, 1.2, 0.55), (0, 1.2, 0.65), "boom", deform=False)
    bpy.ops.object.mode_set(mode='OBJECT')
    pb = rig.pose.bones
    for p in pb: p.rotation_mode = 'XYZ'
    a = pb["piston_housing"].constraints.new('DAMPED_TRACK'); a.target, a.subtarget = rig, "pivot_rod"
    b = pb["piston_rod"].constraints.new('DAMPED_TRACK'); b.target, b.subtarget = rig, "pivot_housing"
    # DAMPED_TRACK aims bone +Y at the target bone's HEAD (head_tail=0) -> the opposite pivot.
    # Targeting piston_rod/piston_housing directly = "Dependency cycle detected" (verified).
    pb["boom"].lock_rotation = (True, True, False)
    lim = pb["boom"].constraints.new('LIMIT_ROTATION'); lim.owner_space = 'LOCAL'
    lim.use_limit_z = True; lim.min_z = math.radians(-35); lim.max_z = math.radians(25)
    return rig

if __name__ == "__main__":
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    vl = bpy.context.view_layer; sc = bpy.context.scene
    rig = build_piston_boom(); pb = rig.pose.bones
    for deg in (-50, -20, 0, 20, 40):
        pb["boom"].rotation_euler.z = math.radians(deg); vl.update()
        hh, rh = pb["piston_housing"].head, pb["piston_rod"].head
        hd = (pb["piston_housing"].tail - hh).normalized(); rd = (pb["piston_rod"].tail - rh).normalized()
        ax = (rh - hh).normalized()
        print(f"boom {deg:>4}deg: pivot dist {(rh-hh).length:.3f}  housing misalign {math.degrees(hd.angle(ax)):.2f}  rod misalign {math.degrees(rd.angle(-ax)):.2f}  boom tip z {pb['boom'].tail.z:.3f}")
    # Gear train + wheel via drivers
    def empty(n):
        o = bpy.data.objects.new(n, None); sc.collection.objects.link(o); o.rotation_mode = 'XYZ'; return o
    g1, g2, car, wheel = empty("Gear12T"), empty("Gear24T"), empty("Car"), empty("Wheel")
    wheel.parent = car
    add_driver(g2, "rotation_euler", 2, "-r * 12 / 24",
               [dict(name="r", id=g1, data_path="rotation_euler[2]")])
    R = 0.35
    add_driver(wheel, "rotation_euler", 0, "-x / R".replace("R", str(R)),   # roll angle = distance / radius
               [dict(name="x", id=car, data_path="location[1]")])
    # sign depends on which way the wheel's local X faces; sample a frame to confirm
    # Driver from a bone's evaluated rotation (TRANSFORMS works reliably for pose bones in LOCAL_SPACE)
    add_driver(g1, "rotation_euler", 2, "", [dict(name="b", type='TRANSFORMS', id=rig, bone_target="boom",
               transform_type='ROT_Z', transform_space='LOCAL_SPACE')], dtype='SUM')
    for deg, y in ((10, 0.0), (20, 1.1), (-30, 2.2)):
        pb["boom"].rotation_euler.z = math.radians(deg); car.location.y = y; vl.update()
        print(f"boom {deg}: gear12 {math.degrees(g1.rotation_euler.z):.1f}  gear24 {math.degrees(g2.rotation_euler.z):.1f}  wheel {math.degrees(wheel.rotation_euler.x):.1f} (expect {-math.degrees(y/R):.1f})")
    print("drivers valid:", all(fc.driver.is_valid for o in (g1, g2, wheel) for fc in o.animation_data.drivers))
```

---

## 6. Rig validation

`validate_rig(rig, meshes)` is a read-only static QA pass. On the robot and lamp templates it reported **0 errors and 0 warnings** ✓. On a deliberately broken rig it caught every planted defect ✓:
- a zero-length bone;
- a perfectly straight IK chain;
- an IK target parented into the chain (cycle);
- 4 unweighted vertices;
- unapplied rig scale;
- `chain_count=0`;
- a CTRL bone with `use_deform=True`;
- no pole and no locks;
- a non-simple driver expression;
- a vertex group with no matching bone;
- bones in no collection.

Two limitations:
- `Driver.is_valid` only turns False **after** the driver has been evaluated. Call `view_layer.update()` (or `frame_set`) before validating drivers.
- The static cycle check covers same-rig parent, constraint-target and IK-chain edges. For cross-object cycles, use the runtime check below.

```python
import bpy, math
from mathutils import Vector

def validate_rig(rig, meshes=None, min_bone_len=1e-3, straight_tol_deg=0.05):
    """Static rig QA. Returns {'errors': [...], 'warnings': [...], 'stats': {...}}. Read-only."""
    E, W = [], []
    arm = rig.data; bones = arm.bones; pb = rig.pose.bones
    # 1. object transform
    if any(abs(s - 1) > 1e-4 for s in rig.scale): W.append(f"rig scale {tuple(round(s,4) for s in rig.scale)} not applied (IK/stretch/physics scale oddly); apply with transform_apply(location=False, rotation=True, scale=True) in REST pose")
    if rig.matrix_world.determinant() < 0: E.append("rig has negative scale (mirrored) -> flipped rolls/IK")
    # 2. bones
    for b in bones:
        if b.length < min_bone_len: E.append(f"bone '{b.name}' zero/near-zero length ({b.length:.2e})")
        if not b.collections: W.append(f"bone '{b.name}' is in no bone collection")
    deform = {b.name for b in bones if b.use_deform}
    for b in bones:
        if b.name.upper().startswith(("CTRL", "MCH", "WGT", "IK_", "POLE")) and b.use_deform:
            W.append(f"control/mechanism bone '{b.name}' has use_deform=True")
    # 3. constraints
    deps = {b.name: set() for b in bones}      # bone -> bones it depends on (same rig)
    for b in bones:
        if b.parent: deps[b.name].add(b.parent.name)
    for p in pb:
        for c in p.constraints:
            if not c.is_valid: E.append(f"constraint '{c.name}' on '{p.name}' is invalid (missing/self target?)")
            if c.mute or not c.enabled: W.append(f"constraint '{c.name}' on '{p.name}' muted/disabled")
            for attr in ("subtarget", "pole_subtarget"):
                if getattr(c, attr.replace("sub", "") if attr=="subtarget" else "pole_target", None) == rig and getattr(c, attr, ""):
                    deps[p.name].add(getattr(c, attr))
            if c.type == 'IK':
                chain, cur = [], p
                while cur and (c.chain_count == 0 or len(chain) < c.chain_count):
                    chain.append(cur); cur = cur.parent
                if c.chain_count == 0: W.append(f"IK on '{p.name}' has chain_count=0 (= whole hierarchy up to root!)")
                for cb in chain[1:]:  # whole chain depends on target
                    if c.target == rig and c.subtarget: deps[cb.name].add(c.subtarget)
                    if c.pole_target == rig and c.pole_subtarget: deps[cb.name].add(c.pole_subtarget)
                # straight-chain check (IK can't decide a bend direction)
                for a, b2 in zip(chain[1:], chain[:-1]):
                    va = bones[a.name].tail_local - bones[a.name].head_local    # armature space!
                    vb = bones[b2.name].tail_local - bones[b2.name].head_local  # (Bone.head/tail are parent-relative)
                    ang = math.degrees(va.angle(vb)) if va.length and vb.length else 0
                    if ang < straight_tol_deg:
                        E.append(f"IK chain '{a.name}'->'{b2.name}' is perfectly straight in rest pose: IK will not bend; pre-bend the joint")
                if c.pole_target is None and len(chain) >= 2 and not all(x.lock_ik_x or x.lock_ik_z for x in chain):
                    W.append(f"IK on '{p.name}': no pole target and no IK axis locks -> chain may twist/flip")
    # cycle detection (DFS)
    state = {}
    def dfs(n, stack):
        state[n] = 1; stack.append(n)
        for m in deps.get(n, ()):
            if state.get(m) == 1: E.append("dependency cycle: " + " -> ".join(stack[stack.index(m):] + [m])); continue
            if m in deps and not state.get(m): dfs(m, stack)
        stack.pop(); state[n] = 2
    for n in deps:
        if not state.get(n): dfs(n, [])
    # 4. rotation modes
    for p in pb:
        free = sum(1 for l in p.lock_rotation if not l)
        if p.rotation_mode not in ('QUATERNION', 'AXIS_ANGLE') and free == 3 and not p.parent:
            W.append(f"'{p.name}' is a free-rotating root/control in Euler {p.rotation_mode}: gimbal-lock risk (use QUATERNION)")
    # 5. drivers on the rig + deformed meshes
    ids = [rig, arm] + list(meshes or [])
    for idb in ids:
        ad = getattr(idb, "animation_data", None)
        for fc in (ad.drivers if ad else []):
            d = fc.driver
            if not d.is_valid: E.append(f"driver {idb.name}.{fc.data_path}[{fc.array_index}] invalid")
            for v in d.variables:
                if not v.is_name_valid: E.append(f"driver var name '{v.name}' invalid")
            if d.type == 'SCRIPTED' and not d.is_simple_expression:
                W.append(f"driver {idb.name}.{fc.data_path}: not a 'simple expression' -> needs Python auto-exec (blocked in --factory-startup / untrusted files)")
    # 6. skinning
    stats = {"bones": len(bones), "deform_bones": len(deform)}
    for me in meshes or []:
        mods = [m for m in me.modifiers if m.type == 'ARMATURE' and m.object == rig]
        if me.parent == rig and me.parent_type == 'BONE':
            if me.parent_bone not in bones: E.append(f"'{me.name}' bone-parented to missing bone '{me.parent_bone}'")
            continue
        if not mods: W.append(f"mesh '{me.name}' has no Armature modifier targeting '{rig.name}'"); continue
        if any(abs(s - 1) > 1e-4 for s in me.scale): W.append(f"mesh '{me.name}' unapplied scale {tuple(me.scale)}")
        vg_names = {g.index: g.name for g in me.vertex_groups}
        orphan = [n for n in vg_names.values() if n not in bones]
        if orphan: W.append(f"'{me.name}': vertex groups with no bone: {orphan[:5]}")
        bad = [n for n in vg_names.values() if n in bones and n not in deform]
        if bad: W.append(f"'{me.name}': groups for NON-deform bones (ignored): {bad[:5]}")
        unweighted, over = 0, 0
        for v in me.data.vertices:
            s = sum(g.weight for g in v.groups if vg_names.get(g.group) in deform)
            if s < 1e-4: unweighted += 1
            elif s > 1.0 + 1e-3: over += 1
        if unweighted: E.append(f"'{me.name}': {unweighted} verts with zero deform weight (will stay behind)")
        if over: W.append(f"'{me.name}': {over} verts with weight sum > 1 (normalize)")
        stats[me.name] = {"verts": len(me.data.vertices), "unweighted": unweighted}
    return {"errors": E, "warnings": W, "stats": stats}

if __name__ == "__main__":
    import sys; sys.path.insert(0, ".")          # robot_arm.py / lamp.py / mech.py = §4.4 / §5.1 / §5.3
    import robot_arm, lamp, mech
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    r1 = robot_arm.build_robot_arm(); r2 = lamp.build_desk_lamp(); r2.location.x = 2
    print("robot", validate_rig(r1)); print("lamp", validate_rig(r2))
    # Broken rig: straight chain, chain_count 0, cycle via IK target parented to chain, zero bone, bad weights
    vl = bpy.context.view_layer
    arm = bpy.data.armatures.new("Bad"); bad = bpy.data.objects.new("Bad", arm); bpy.context.scene.collection.objects.link(bad)
    bad.scale = (1, 1, 2); vl.objects.active = bad
    bpy.ops.object.mode_set(mode='EDIT'); eb = arm.edit_bones
    a = eb.new("a"); a.head = (0,0,0); a.tail = (0,0,1)
    b = eb.new("b"); b.head = (0,0,1); b.tail = (0,0,2); b.parent = a; b.use_connect = True
    t = eb.new("CTRL_t"); t.head = (0,0,2); t.tail = (0,0.2,2); t.parent = a          # target parented INTO chain
    z = eb.new("z"); z.head = z.tail = (1,1,1)
    bpy.ops.object.mode_set(mode='OBJECT')
    ik = bad.pose.bones["b"].constraints.new('IK'); ik.target = bad; ik.subtarget = "CTRL_t"
    bpy.ops.mesh.primitive_cube_add(); cube = bpy.context.active_object
    m = cube.modifiers.new("Arm", 'ARMATURE'); m.object = bad
    g = cube.vertex_groups.new(name="a"); g.add([0, 1, 2], 1.0, 'REPLACE')
    cube.vertex_groups.new(name="CTRL_t").add([3], 1.0, 'REPLACE')
    cube.vertex_groups.new(name="ghost")
    fc = cube.driver_add("location", 0); fc.driver.expression = "__import__('os') and 1"
    print("fcurve modifiers after driver_add:", len(fc.modifiers))
    res = validate_rig(bad, [cube])
    for e in res["errors"]: print("  E:", e)
    for w in res["warnings"]: print("  W:", w)
```

**Runtime cycle detection (✓ message format).** Depsgraph cycles go to the console, not to Python, during `view_layer.update()`:
```
00:00.308  depsgraph        | WARNING Dependency cycle detected:
                            |   OBE2/TRANSFORM_CONSTRAINTS() depends on
                            |   OBE1/TRANSFORM_FINAL() via 'Copy Location'
00:00.308  depsgraph        | WARNING Detected 2 dependency cycles
```
Run the build script in a subprocess, capture stdout and stderr, and fail when the output contains `Dependency cycle detected`. Lines are prefixed `OB<object>/<bone>/BONE_CONSTRAINTS()`, so the offending object and bone can be parsed out. Python `print` output can appear *after* these lines, because stdout is buffered.

---

## 7. Bug catalogue (symptom → cause → fix)

| Symptom | Cause | Fix |
|---|---|---|
| `RuntimeError: … not in edit mode, cannot add an editbone` ✓ | `edit_bones.new` called in Object Mode | `view_layer.objects.active = rig; bpy.ops.object.mode_set(mode='EDIT')` |
| `mode_set.poll() Context missing active object` ✓ | No active object (common after `bpy.data.objects.remove`) | Set `view_layer.objects.active`, or use `temp_override` |
| Bone names read as `''` and edits are lost ✓ | EditBone reference used after leaving Edit Mode | Re-fetch `arm.bones[name]` / `rig.pose.bones[name]`; compute edit-space values before switching |
| `AttributeError: layers` / `bone_groups` ✓ | Pre-4.0 tutorial code | `arm.collections` + `bone.color.palette` |
| IK chain does not bend ✓ | Rest chain perfectly straight | Pre-bend 2–5° toward the knee/elbow |
| Whole spine or root bends when moving a hand | `chain_count=0` default ✓ | Set `chain_count` explicitly |
| Elbow flips 90–180°, or rest pose "pops" when IK is enabled ✓ | Wrong `pole_angle` | Formula in §4.2, computed from EditBones |
| IK freezes or misses the target ✓ | IK locks or limits on the wrong local axis/sign | Remember `align_roll(v)` → local **Z**=v; check `ik_min/max` signs |
| IK channels read 0 after solving ✓ | IK never writes `matrix_basis` | Read `pose_bone.matrix`, or `nla.bake(visual_keying=True)` |
| Object jumps when bone-parented ✓ | Bone parent space is at the bone tail | Save and restore `matrix_world` |
| Part pivots move to the world origin ✓ | `transform_apply(scale=True)` also applies location (defaults True) | Pass `location=False, rotation=False, scale=True` |
| `Dependency cycle detected` ✓ | Mutual tracking, or a target parented under its own chain | Helper pivots / root-parented controls |
| `driver_add() takes no keyword arguments` ✓ | `index=` keyword | `driver_add(path, idx)` positionally |
| Driver reads 0/360 jumps ✓ | Object TRANSFORMS var in `LOCAL_SPACE` | SINGLE_PROP `rotation_euler[i]` or `TRANSFORM_SPACE` |
| Driver shows an error and outputs 0 in factory/untrusted runs ✓ | Non-simple expression with auto-exec disabled | Rewrite as a simple expression (`Driver.is_simple_expression`) |
| Clamp "not working" when read from `rotation_euler` ✓ | Constraints don't write channels | Read `matrix_world` / `pose_bone.matrix` |
| Mesh parts lag behind or tear ✓ | Unweighted verts, or groups for non-deform bones | Validator §6; `ARMATURE_AUTO` only weights deform bones |
| Gimbal lock on free controls ◐ | Euler on 3-DOF bones | `QUATERNION` for root, IK controls and ball joints; Euler for 1-DOF hinges |
| Weird IK/stretch with a scaled rig ◐ | Unapplied object scale on the armature | Apply in REST pose (§3) |
| Mirror flips rolls ◐ | Negative object scale on the rig | Validator flags `determinant() < 0` |

---

## 8. Sources and further reading (◐, not re-fetched this session)
- Blender Manual, Rigging: Armatures, Bones (Roll, Relations), Bone Collections, Pose Mode / IK Solvers, Constraints reference (IK, Damped Track, Locked Track, Stretch To, Limit Rotation). https://docs.blender.org/manual/en/latest/animation/armatures/ and https://docs.blender.org/manual/en/latest/animation/constraints/
- Blender 4.0 release notes, Animation & Rigging: Bone Collections replace Armature Layers and Bone Groups; bone colors moved to `Bone.color` / `PoseBone.color`. https://developer.blender.org/docs/release_notes/4.0/animation_rigging/
- Blender Manual, Drivers: "Simple Expressions" are evaluated without Python, and Python expressions need Auto Run Python Scripts. https://docs.blender.org/manual/en/latest/animation/drivers/
- Blender Python API: `bpy.types.EditBone.align_roll`, `KinematicConstraint`, `DriverTarget`, `BoneCollections`. https://docs.blender.org/api/current/
- Blender StackExchange community answer for calculating the IK pole angle (the `get_pole_angle` / `signed_angle` formula re-verified in §4.2).
- Rigify conventions (DEF/MCH/ORG/CTRL naming, layered collections, X-axis bend). Ships with Blender as an extension.

All verification scripts lived in the agent scratchpad and are reproduced inline above (§4.4, §5.1, §5.3, §6). Every one runs headless with:
`/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup --python <script>.py`
