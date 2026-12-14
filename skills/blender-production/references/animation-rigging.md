# Animation & Rigging (Blender 5.3.1 slotted actions)

> **TL;DR**
> 1. Pivots sit at joints: `B.parent_at(child, parent, pivot=joint_world)` moves the origin to the joint and keeps `matrix_world`, so nothing jumps. Mechanical parts are rigidly parented, one object per link.
> 2. Key through `B.key` / `B.key_with_overshoot` / `B.stagger_keys`. `action.fcurves` is gone in 5.x, and an action without a bound `action_slot` silently does not animate.
> 3. Motion numbers at 24 fps: anticipation 3–6 f, overshoot 5–15%, settle 6–12 f, overlapping stagger 2–4 f per link. Loops end on exactly the start pose.
> 4. Never start and stop every channel on the same frames. Never leave LINEAR keys on organic or camera moves. Always use `AUTO_CLAMPED` handles (`AUTO` overshoots holds).
> 5. Gate motion before any material work: `B.analyze_motion`, `B.check_joint_integrity`, `B.check_ground_contact_and_clipping`, then view `B.render_motion_filmstrip` (speed sparkline included).

## 1. Pivots and parenting

```python
B.set_pivot(lid, hinge_world)                        # origin moves, geometry and children stay put
B.parent_at(link1, base,  pivot=(0, 0, 0.20))        # shoulder
B.parent_at(link2, link1, pivot=(0, 0, 0.75))        # elbow
B.parent_at(link3, link2, pivot=(0, 0, 1.20))        # wrist
B.parent_at(gripper_mesh, rig, bone_name="fore")     # rigid bone parenting, no jump
```

- `parent_at` resets `matrix_parent_inverse` to identity and restores `matrix_world`. Raw `obj.parent_bone = ...` jumps the child, because bone parent space is at the bone **tail** (measured z 1.1 → 2.37).
- Call `set_pivot` / `parent_at` **before** keying location; keys override the new origin.
- `bpy.ops.object.transform_apply()` defaults to location, rotation and scale all True. Pass all three flags explicitly or the pivot snaps to the world origin. `B.apply_scale(obj)` applies scale only.

| Situation | Binding |
|---|---|
| Robot links, lamp arms, pistons, doors, wheels | rigid parenting (`parent_at`), one object per link |
| One mesh that must bend (cable, hose, character) | Armature modifier + `ARMATURE_AUTO` weights |
| Hard parts inside one joined mesh | Armature modifier + one 1.0-weight vertex group per bone |
| Character elbows and knees | `use_deform_preserve_volume=True` (dual quaternion) |

## 2. Armature chains

```python
rig = B.make_armature_chain("Arm", [(0, 0, 0.2), (0, 0, 0.75), (0, 0, 1.2)],
                            bone_names=["upper", "fore"], ik_target=True, pole_target=True)
rig2 = B.make_armature_chain("Lamp", joints, ik_target=(0.3, 0.1, 0.6), hinge_axis=(1, 0, 0))
ctrl = rig.pose.bones["CTRL_ik_Arm"]                 # key this bone to drive the arm
print(rig["blenduh_chain"], rig.get("blenduh_pole_angle"))
```

- **Pre-bend:** IK cannot bend a perfectly straight chain (the tip stayed put). Collinear joints get a 1.5%-of-length rest bend toward the pole or perpendicular to `hinge_axis`.
- **Pole angle** comes from the exact EditBone formula: 0.0 rest-pose pop in 4/4 configurations, where a hard-coded −90° flipped one elbow 180°.
- **`hinge_axis`** rolls each bone so local Z = hinge (`align_roll(h)`), locks IK and rotation on X/Y, and uses XYZ Euler. Free limbs use quaternions. Don't combine a pole with axis locks that forbid the needed twist (0.26–0.77 m IK error).
- IK goes on the last bone with `chain_count` = chain length. The default `chain_count=0` bends the whole hierarchy to the root.
- Controls (`CTRL_ik_*`, pole) are parented to the root, never into the chain, which would create a dependency cycle.
- Bone collections `Deform` / `Controls` via `arm.collections`; colours via `bone.color.palette` (`THEME01`…). `arm.layers` and `pose.bone_groups` raise `AttributeError`.
- Edit bones exist only in Edit Mode. `mode_set` needs an active object (`view_layer.objects.active = rig`, or `temp_override`). EditBone references go stale silently (name reads `''`) after leaving Edit Mode.
- IK never writes `matrix_basis`. Read the evaluated `pose_bone.matrix`, or bake: `bpy.ops.nla.bake(visual_keying=True, clear_constraints=True, bake_types={'POSE'})` (0.0 drift).
- `driver_add(path, index)` is positional-only in 5.x; `index=` raises `TypeError`. Use simple driver expressions, since factory or untrusted runs disable Python drivers.

## 3. Keying (5.x slotted actions)

```python
B.key(door, "rotation_euler", {1: 0.0, 24: math.radians(95)}, index=2)       # one channel
B.key(cube, "location", {1: (0, 0, 0), 12: (0, 0, 0.3), 24: (0.4, 0, 0)})    # whole vector
B.key(rig, 'pose.bones["CTRL_ik_Arm"].location', {1: (0, 0, 0), 30: (0.2, 0.1, -0.3)})
B.key_with_overshoot(lid, "rotation_euler", 10, 34, 0.0, math.radians(110),
                     overshoot_pct=0.08, settle_frames=8,
                     anticipation_pct=0.12, anticipation_frames=4, index=0)
B.stagger_keys([link1, link2, link3], "rotation_euler",
               [{1: 0, 30: 0.6}, {1: 0, 30: 0.7}, {1: 0, 30: 0.5}], offset_frames=3, index=1)
```

- `key` inserts all keys first with `options={'FAST'}`, then re-indexes `fc.keyframe_points` to set interpolation and handles, then calls `fc.update()` once. Cached Keyframe references go stale after **both** `insert()` and `update()`, so never mutate a held `kp`.
- `key_with_overshoot` writes: optional anticipation → peak past target at `frame_end − settle_frames` → counter-swing of 0.28 × overshoot → target. Four editable Bezier keys, not dense spring samples.
- `stagger_keys` accepts one prop path or a list per object (several pose bones of one rig) and one dict or a list of dicts (per-object amplitude).

**Raw API when you must:**

```python
cb = B.get_or_create_channelbag(obj)                 # binds anim_data.action_slot (critical)
fc = cb.fcurves.ensure("location", index=2, group_name="Object Transforms")
# action.layers[0].strips[0].channelbag(slot).fcurves  # read path; anim_utils.action_get_channelbag_for_slot
```

| Trap (5.3.1) | Fix |
|---|---|
| `action.fcurves`, `action.groups`, `action.id_root` removed | channelbag via `B.get_or_create_channelbag` or `bpy_extras.anim_utils` |
| `ad.action = act` binds a slot only if its identifier matches `OB<name>` | always set `ad.action_slot = slot` explicitly |
| Second `layers.new()` / `strips.new()` raises | max one layer and one strip per action: reuse `[0]` |
| `fcurves.new(..., action_group=)` | renamed `group_name=` |
| `hasattr(bpy.types.Action, "slots")` is False | test `"slots" in bpy.types.Action.bl_rna.properties` |
| Shader animation lives on `mat.node_tree` (`NODETREE` slot) | material must be on a scene object to evaluate |
| Camera transform vs lens | one action, two slots: `OBJECT` (location/rotation) + `CAMERA` (lens, focus) |
| `FModifierNoise` default `blend_type='REPLACE'` erases the move | `mod.blend_type = 'ADD'` |
| `BACK`/`ELASTIC` with `amplitude=0, period=0` | no ringing; leave defaults (back 1.70158) or set `amplitude=1.5, period=6` |

## 4. The principles as numbers (24 fps; scale frames by fps/24)

| Principle | Number | blenduh move |
|---|---|---|
| Anticipation | 3–6 f, pull back 10–25% of the travel | `key_with_overshoot(anticipation_pct=0.10–0.25, anticipation_frames=3–6)` |
| Overshoot | 5–15% (heavy product 5–8%, snappy 10–15%; damping ζ 0.6 ≈ 9.5%) | `overshoot_pct=0.05–0.15` |
| Settle | 6–12 f after the peak | `settle_frames=6–12` |
| Overlap / follow-through | 2–4 f per link down the chain; amplitude ×0.7–0.9 heavy, ×1.05–1.35 whip | `stagger_keys(offset_frames=2–4)` |
| Slow in / out | zero slope at rest poses | default `ease="EASE_IN_OUT"`, `AUTO_CLAMPED` |
| Arcs | breakdown at mid-move lifted 10–30% of the travel | add a middle key; never straight XYZ lerps |
| Timing | snap 6–10 f · gesture 12–20 f · product or camera reveal 48–96 f · hold to read 18–36 f | vary spacing per beat |
| Squash & stretch | s∥ 0.75–1.35, s⊥ = 1/√s∥; grounded origin | `key(obj, "scale", ...)` |
| Secondary action | 15–35% of the primary amplitude, phase-offset | Noise F-modifier, ADD, scale 12–30, strength 0.005–0.03 |
| Appeal | 1–2% drift in holds instead of dead freezes | `MOT_STATIC` warns on holds ≥ 1 s |
| Loop | last frame = first pose and velocity | key the end frame with the start value; `analyze_motion(obj, loop=True)` |

Pick-and-place: the arm leads, the wrist follows 2–3 f later, and the gripper closes only after the arm settles. The carried object never teleports: it is on the gripper from the grab frame to the release frame.

## 5. Motion QA gates

```python
v = B.analyze_motion(link3)                              # or (rig, "fore") for a bone
v = B.analyze_motion(turntable, allow_constant_speed=True)
B.check_joint_integrity([(base, link1), (link1, link2), ((rig, "fore"), gripper)])
B.check_ground_contact_and_clipping([link1, link2, link3, cube], static_objs=[base, tray],
                                    allow_pairs=[(base, link1), (link1, link2), (link2, link3)])
B.render_motion_filmstrip(bpy.context.scene, "out/film.png", num_frames=8, focus_obj=gripper)
B.render_mp4(bpy.context.scene, "out/anim.mp4", quality="review")   # engine="AUTO": scene engine; samples=n
B.review("out/motion", include_motion=True)
```

| Code | Severity | Means | Fix |
|---|---|---|---|
| `MOT_TELEPORT` | fail | one-frame jump > 6× median step, or > 45° snap | missing key or CONSTANT interpolation; key the transition |
| `MOT_VELOCITY_POP` | fail | velocity discontinuity or speed spike | `AUTO_CLAMPED`, add a breakdown, spread the keys |
| `MOT_ROTATION_FLIP` | fail | > 120° in one frame | quaternions, or unwrap the Euler values |
| `MOT_CONSTANT_SPEED` | fail ≥ 50% of moving frames, else warn | robotic linear motion | ease and overshoot; `allow_constant_speed` for conveyors |
| `MOT_SIMULTANEOUS_KEYS` | warn | ≥ 80% of channels keyed on the same frames | `stagger_keys` |
| `MOT_LINEAR_KEYS` | warn | > 35% LINEAR keys | Bezier + `AUTO_CLAMPED` |
| `MOT_STATIC` | warn | never moves, or dead holds ≥ 1 s | moving hold |
| `MOT_LOOP_NOT_CLOSED` | fail (`loop=True`) | start ≠ end pose | key the end frame with the start values |
| `MOT_JOINT_DETACHED` | fail | anchor drift > 2 mm | pivot not at the joint: `parent_at(..., pivot=)` |
| `MOT_GROUND_PENETRATION` | fail | min z < ground − 2 mm | re-key height; `B.place` the rest pose |
| `MOT_INTERPENETRATION` | fail | BVH overlap in any frame | re-time, or `allow_pairs` for adjacent hinged links |
| `MOT_FLOATING` | warn | unparented mover never touches anything | ground it or parent it |

- `check_joint_integrity` with 2-tuples infers the anchor at the child's origin at `frame_start`; 4-tuples take explicit local anchors.
- Contact checks shrink surfaces by `tolerance`, so resting contact is not a hit. Without `allow_pairs`, every hinged neighbour pair is flagged and the gate gets ignored.
- **Filmstrip:** `select_mode="EXTREMES"` picks the start, end, speed peak, largest pop and local stops, so pops cannot hide between even samples. Read it for spacing (bunched at extremes, spread mid-move), arcs, contact, 2–4 f overlap and loop closure. The speed sparkline shows eases as smooth hills; a flat plateau is constant speed and a spike is a pop.
- `render_mp4` defaults to `engine="AUTO"`: it renders with the scene's own engine (Cycles or EEVEE), so the MP4 matches `final.png` lighting and exposure. `samples=n` overrides the tier (`B.deliver(..., samples=n)` / `blender_cli.py deliver --samples N` pass it through). It sets `media_type='VIDEO'` before `FFMPEG`, writes MPEG4/H.264, checks the `ftyp` box, then restores PNG output.
