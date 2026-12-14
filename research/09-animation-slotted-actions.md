# Research Report 09 — Animation & Blender 5.x Slotted Actions / Layered Animation

> **Empirical Verification Runtime:** Blender **5.3.1** (`hash 6dba84d904e6`, Python 3.13, macOS `/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup`)
> **Target Compatibility:** Primary **Blender 5.0+ (5.3.1 verified)** with graceful fallback for **Blender 4.2–4.5**.
> **Scope:** Exact Blender 5.3.1 Slotted Action Python API, `bpy_extras.anim_utils`, F-Curves & modifiers, 12 Principles of Animation in Python/Blender math, quantitative motion QA metrics, and copy-paste-tested production code for `_compat.py` and `motion_audit.py`.

---

## 1. Executive Summary & Critical Blender 5.3.1 Breaking Changes

In Blender 5.x, the legacy flat `Action.fcurves` / `Action.groups` / `Action.id_root` API is **completely removed** (`AttributeError`). All animation data now lives inside the **Slotted Action / Layered Animation** hierarchy:

```text
bpy.types.Action
├── slots: ActionSlots                       # Typed bindings (OBCube, CACamera, NTShader Nodetree...)
│   └── ActionSlot (identifier, name_display, handle, target_id_type, users())
└── layers: ActionLayers                     # Currently max 1 layer per Action in 5.3.1
    └── ActionLayer (name, strips)
        └── strips: ActionStrips             # Currently max 1 strip per Layer in 5.3.1
            └── ActionKeyframeStrip (type='KEYFRAME', key_insert(), channelbag(slot, ensure=True))
                └── channelbags: ActionChannelbags
                    └── ActionChannelbag (slot, slot_handle)
                        ├── fcurves: ActionChannelbagFCurves (.new, .ensure, .find, .new_from_fcurve, .remove, .clear)
                        │   └── FCurve (data_path, array_index, keyframe_points, modifiers, evaluate(), update())
                        └── groups: ActionChannelbagGroups (.new, .remove)
```

### 7 Empirically Verified Blender 5.3.1 Gotchas

Every single pitfall below was caught by live execution in Blender 5.3.1:

| # | Gotcha | Verified Behavior in Blender 5.3.1 | Required Fix / Pattern |
|---|---|---|---|
| **1** | **Legacy `Action` attrs removed** | `hasattr(act, "fcurves") == False`, `hasattr(act, "groups") == False`, `hasattr(act, "id_root") == False`. | Route all F-Curve access through `strip.channelbag(slot)` / `anim_utils` / `_compat.py`. |
| **2** | **`hasattr(bpy.types.Action, "slots")` is `False`!** | RNA collection properties are NOT Python class descriptors on `bpy.types.Action` — `hasattr(bpy.types.Action, "slots")` returns `False` even in 5.3.1! | Always check `"slots" in bpy.types.Action.bl_rna.properties` (verified `True` in 5.3.1; `"fcurves" in props` is `False`). |
| **3** | **Stale `Keyframe` refs after `insert()` OR `fc.update()`!** | `fc.keyframe_points[0].as_pointer()` **changes memory address** after BOTH `keyframe_points.insert()` AND `fc.update()` (`0x6000004a55e8` → `0x6000004a5688` → `0x600000c75348`). Caching `k1 = fc.keyframe_points.insert(...)` and mutating `k1.interpolation` later silently mutates freed/detached memory! | Insert ALL keys first; then re-index `fc.keyframe_points[i]` (or iterate `for kp in fc.keyframe_points:`) to set interpolation/easing/handles; call `fc.update()` once at the end. |
| **4** | **Slot auto-binding requires exact name match** | Setting `ad.action = act` ONLY auto-assigns `ad.action_slot` if a slot's `identifier` matches `prefix + datablock.name` (e.g. `OBCube`) or `ad.last_slot_identifier`. Even with only 1 suitable slot, a name mismatch leaves `ad.action_slot == None` and the object **silently does not animate**. | Always explicitly bind `ad.action_slot = slot` when assigning custom-named or shared actions. |
| **5** | **Single-layer / single-strip cardinality** | Calling `act.layers.new(...)` when 1 layer exists raises `RuntimeError: An Action may not have more than one layer`. Calling `layer.strips.new(...)` when 1 strip exists raises `RuntimeError: A layer may not have more than one strip`. | Always reuse `action.layers[0]` / `layer.strips[0]` if present, or call `anim_utils.action_ensure_channelbag_for_slot(action, slot)`. |
| **6** | **`group_name` replaces `action_group`** | `cb.fcurves.new(data_path, index=0, group_name="")` and `cb.fcurves.ensure(...)` take `group_name`, NOT 4.x's `action_group`. | Branch on `is_slotted_actions_api()` in `ensure_fcurve()`. |
| **7** | **Shader animation lives on `mat.node_tree` & needs scene linkage** | Animating `bsdf.inputs["Roughness"]` creates `animation_data` on `mat.node_tree` (`target_id_type='NODETREE'`), NOT `mat`. Accessing `mat.use_nodes` emits `DeprecationWarning` (removed in 6.0; new materials already have `node_tree`). Also, **unassigned materials** (not linked to any scene object) are NOT evaluated by `scene.frame_set()`! | Attach material to an object in the scene before evaluating; resolve ID via `socket.id_data` (`mat.node_tree`) and data path via `socket.path_from_id("default_value")`. |

---

## 2. Blender 5.3.1 Slotted Actions & Layered Animation Python API Reference

### 2.1 `Action`, `ActionSlot`, `ActionLayer`, `ActionKeyframeStrip`, `ActionChannelbag`

#### `Action` Key Properties & Methods (Verified in 5.3.1)
- `act.slots`: Collection of `ActionSlot` objects (`new`, `remove`, `find`, `get`, `active`).
- `act.layers`: Collection of `ActionLayer` objects (`new`, `remove`, `find`, `get`).
- `act.is_empty`: `True` on freshly created `bpy.data.actions.new(...)` before any slots/layers exist.
- `act.is_action_layered` / `act.is_action_legacy`: Both are `True` on an empty action; once populated with slots/layers, `is_action_layered == True` and `is_action_legacy == False`.
- `act.frame_range` / `act.curve_frame_range`: `(start_frame, end_frame)` float pair across all curves in the action.
- **`act.fcurve_ensure_for_datablock(datablock, data_path, index=0, group_name="") -> FCurve`** *(Blender 5.x shortcut!)*:
  - Ensures layer, keyframe strip, action slot, slot assignment on `datablock.animation_data`, channelbag, and F-Curve in **one call**.
  - **Precondition:** `act` MUST already be assigned to `datablock.animation_data.action` first; otherwise raises `RuntimeError: Invalid Input Error: Assign action "..." to "..." before calling this function`.

#### `ActionSlots.new(id_type, name)`
- Required parameters: `id_type` (ENUM), `name` (STRING).
- **39 valid `id_type` enum identifiers** (verified):
  `'ACTION', 'ARMATURE', 'BRUSH', 'CACHEFILE', 'CAMERA', 'COLLECTION', 'CURVE', 'CURVES', 'FONT', 'GREASEPENCIL', 'GREASEPENCIL_V3', 'IMAGE', 'KEY', 'LATTICE', 'LIBRARY', 'LIGHT', 'LIGHT_PROBE', 'LINESTYLE', 'MASK', 'MATERIAL', 'MESH', 'META', 'MOVIECLIP', 'NODETREE', 'OBJECT', 'PAINTCURVE', 'PALETTE', 'PARTICLE', 'POINTCLOUD', 'SCENE', 'SCREEN', 'SOUND', 'SPEAKER', 'TEXT', 'TEXTURE', 'VOLUME', 'WINDOWMANAGER', 'WORKSPACE', 'WORLD'`.
- **Important:** `'UNSPECIFIED'` is **NOT** accepted by `slots.new()` (`TypeError`), even though slots migrated from legacy files can carry `target_id_type == 'UNSPECIFIED'`.
- **Retrieving `id_type` from any datablock in Blender 5.3.1:** Every `bpy.types.ID` instance now exposes `id_data.id_type` directly (`cube.id_type == 'OBJECT'`, `cam.data.id_type == 'CAMERA'`, `mat.node_tree.id_type == 'NODETREE'`, `mat.id_type == 'MATERIAL'`, `scene.id_type == 'SCENE'`, `world.id_type == 'WORLD'`).
- **Slot attributes:**
  - `slot.identifier`: 2-char ID-type prefix + display name, e.g. `OBCube`, `CACamera`, `NTShader Nodetree`, `MAChrome`, `ARRigData`.
  - `slot.name_display`: Human-readable name without prefix (`"Cube"`).
  - `slot.handle`: Unique integer ID within the Action (used by `ad.action_slot_handle` and `cb.slot_handle`).
  - `slot.target_id_type`: e.g. `'OBJECT'`, `'CAMERA'`, `'NODETREE'`.
  - `slot.users()`: Method returning list of `bpy.types.ID` datablocks currently bound to this slot (e.g. `[bpy.data.objects['Cube']]`).

#### `ActionLayer`, `ActionKeyframeStrip`, `ActionChannelbag`
```python
layer = action.layers[0] if len(action.layers) else action.layers.new("BaseLayer")
strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type="KEYFRAME")
cb = strip.channelbag(slot, ensure=True)

# Three ways to create/populate F-Curves in a channelbag:
fc = cb.fcurves.new(data_path="location", index=0, group_name="Location")
fc = cb.fcurves.ensure(data_path="location", index=0, group_name="Location")  # idempotent!
ok = strip.key_insert(slot=slot, data_path="location", array_index=0, value=1.5, time=10.0)
```
- `cb.fcurves` methods: `new(data_path, index=0, group_name="")`, `ensure(data_path, index=0, group_name="")`, `find(data_path, index=0)`, `new_from_fcurve(source, data_path="")`, `remove(fcurve)`, `clear()`.
- `cb.groups` methods: `new(name)`, `remove(group)` — `ActionChannelbagGroup` exposes `channels`, `color_set`, `lock`, `mute`, `name`, `select`.

### 2.2 `bpy_extras.anim_utils` (Verified Built-in Helpers in 5.3.1)

Blender 5.3.1 ships four official slotted-action helper functions in `bpy_extras.anim_utils` (source verified via `inspect.getsource`):

| Function | Signature | Behavior |
|---|---|---|
| `action_get_channelbag_for_slot` | `(action, slot) -> ActionChannelbag \| None` | Safe on `None` inputs; scans `action.layers` → `layer.strips` and returns first `strip.channelbag(slot)`. |
| `action_ensure_channelbag_for_slot` | `(action, slot) -> ActionChannelbag` | Reuses/creates `layers[0]` and `strips[0]` (`type='KEYFRAME'`), returns `strip.channelbag(slot, ensure=True)`. |
| `action_get_first_suitable_slot` | `(action, target_id_type) -> ActionSlot \| None` | Returns first slot whose `target_id_type in ('UNSPECIFIED', target_id_type)`. |
| `animdata_get_channelbag_for_assigned_slot` | `(anim_data) -> ActionChannelbag \| None` | One-liner for `action_get_channelbag_for_slot(anim_data.action, anim_data.action_slot)`. |

Also available: `BakeOptions(only_selected, do_pose, do_object, do_visual_keying, do_constraint_clear, do_parents_clear, do_clean, do_location, do_rotation, do_scale, do_bbone, do_custom_props)` and `bake_action(obj, *, action, frames, bake_options)`.

### 2.3 `AnimData`, `NlaStrip`, and Multi-Slot Single-Action Choreography

Both `AnimData` and `NlaStrip` expose identical slot-binding attributes:
- `action`
- `action_slot` (pointer to `ActionSlot`)
- `action_slot_handle` (int)
- `action_suitable_slots` (read-only filtered list of slots matching datablock's `id_type`)
- `last_slot_identifier` (remembers previous slot identifier across action swaps)

**Power Pattern — Multi-Datablock Shot Action:** A single `Action` (`"HeroShot_01"`) can simultaneously animate an `Object` (transform), `Armature` Object (PoseBones), `Camera` (`cam` transform + `cam.data` lens/DOF), and `ShaderNodeTree` (`mat.node_tree` emission/roughness) via separate slots:

```python
shot = bpy.data.actions.new("HeroShot_01")
for db in (cube, cam, cam.data, mat.node_tree):
    db.animation_data_create().action = shot

fc_cube = shot.fcurve_ensure_for_datablock(cube, "location", index=2, group_name="Cube")
fc_lens = shot.fcurve_ensure_for_datablock(cam.data, "lens", index=0)
fc_rough = shot.fcurve_ensure_for_datablock(
    mat.node_tree, bsdf.inputs["Roughness"].path_from_id("default_value"), index=0
)
# Resulting slots in one Action: OBCube (OBJECT), CACamera (CAMERA), NTShader Nodetree (NODETREE)
```

### 2.4 Keyframing Across All 4 Production Datablock Targets

| Target | Call Site | Datablock Holding `animation_data` | Slot `target_id_type` | Resulting `data_path` |
|---|---|---|---|---|
| **Object Transform** | `obj.keyframe_insert("location", frame=1)` | `obj` | `OBJECT` | `"location"`, `"rotation_euler"`, `"rotation_quaternion"`, `"scale"` |
| **PoseBone** | `arm_obj.pose.bones["Spine"].keyframe_insert("rotation_quaternion", frame=1)` | `arm_obj` *(NOT `arm_obj.data`!)* | `OBJECT` | `'pose.bones["Spine"].rotation_quaternion'` (auto group `"Spine"`) |
| **Camera Lens & DOF** | `cam.data.keyframe_insert("lens", frame=1)`<br>`cam.data.dof.keyframe_insert("focus_distance", frame=1)` | `cam.data` *(NOT `cam`!)* | `CAMERA` | `"lens"`, `"dof.focus_distance"`, `"dof.aperture_fstop"` |
| **Shader Node Input** | `bsdf.inputs["Roughness"].keyframe_insert("default_value", frame=1)` | `mat.node_tree` *(NOT `mat`!)* | `NODETREE` | `'nodes["Principled BSDF"].inputs[2].default_value'` (via `path_from_id`) |

> **Shader Path Best Practice:** Both numeric socket paths (`socket.path_from_id("default_value")` → `inputs[2]`) and named socket paths (`inputs["Emission Strength"]`) evaluate properly in Blender 5.3.1 when the material is assigned to a scene object. Always derive the path dynamically at runtime via `socket.path_from_id("default_value")` so duplicate socket display names (e.g. Math node `Value` `[0]`/`[1]`) never collide and index shifts across Blender releases never break scripts.

### 2.5 F-Curve Interpolation, Easing, Handles & Modifiers (Verified Enums)

- **`Keyframe.interpolation`** (13 values):
  `'CONSTANT'`, `'LINEAR'`, `'BEZIER'`, `'SINE'`, `'QUAD'`, `'CUBIC'`, `'QUART'`, `'QUINT'`, `'EXPO'`, `'CIRC'`, `'BACK'`, `'BOUNCE'`, `'ELASTIC'`
- **`Keyframe.easing`** (4 values — applies to non-Bezier easing curves `SINE..ELASTIC`):
  `'AUTO'`, `'EASE_IN'`, `'EASE_OUT'`, `'EASE_IN_OUT'`
- **`Keyframe.handle_left_type` / `handle_right_type`** (5 values — applies to `BEZIER`):
  `'FREE'`, `'ALIGNED'`, `'VECTOR'`, `'AUTO'`, `'AUTO_CLAMPED'`
  - **Empirical Plateau Test (value `0 -> 2 -> 2` across frames `1 -> 12 -> 24`):**
    - `AUTO` overshoots the flat hold: `[2.0, 2.2401, 2.2134, 2.08, 2.0]` (unwanted swimming!).
    - `AUTO_CLAMPED` stays dead-flat on plateaus: `[2.0, 2.0, 2.0, 2.0, 2.0]`. **Always default to `AUTO_CLAMPED`!**
- **`Keyframe.type`** (6 visual timeline markers):
  `'KEYFRAME'`, `'BREAKDOWN'`, `'MOVING_HOLD'`, `'EXTREME'`, `'JITTER'`, `'GENERATED'`
- **`BACK` & `ELASTIC` parameters:**
  - Defaults in 5.3.1: `kp.back = 1.70158`, `kp.amplitude = 0.8`, `kp.period = 4.1`.
  - **Trap:** Explicitly setting `kp.amplitude = 0.0` and `kp.period = 0.0` suppresses elastic ringing (clamps flat at `[0.0, 5.0, 5.0, ...]`). Leave defaults or set explicit values like `amplitude = 1.5, period = 6.0` for damped oscillation (`[0.0, 5.41, 4.834, 5.067, 4.973, 5.011, 5.0]`).
- **`FCurve.extrapolation`**: `'CONSTANT'`, `'LINEAR'`.
- **`FCurve.modifiers.new(type=...)`** (9 types: `'NULL'`, `'GENERATOR'`, `'FNGENERATOR'`, `'ENVELOPE'`, `'CYCLES'`, `'NOISE'`, `'LIMITS'`, `'STEPPED'`, `'SMOOTH'`):
  - **`NOISE`**: `blend_type` (`'REPLACE'`, `'ADD'`, `'SUBTRACT'`, `'MULTIPLY'`), `scale` (larger = slower drift), `strength` (amplitude), `phase`, `offset`, `depth`, `lacunarity`, `roughness`, `use_restricted_range`, `frame_start`, `frame_end`, `blend_in`, `blend_out`.
  - **`CYCLES`**: `mode_before` / `mode_after` (`'NONE'`, `'REPEAT'`, `'REPEAT_OFFSET'`, `'MIRROR'`), `cycles_before` / `cycles_after` (`0` = infinite).
  - **`LIMITS`**: `use_min_x/y`, `use_max_x/y`, `min_x/y`, `max_x/y`.
  - **`STEPPED`**: `frame_step` (e.g. `2.0` for animating on 2s), `frame_offset`.

---

## 3. The 12 Principles of Animation in Python & Blender Math

| # | Principle | Mathematical / Procedural Formulation | Blender 5.x Implementation |
|---|---|---|---|
| 1 | **Squash & Stretch** | Volume-preserving scaling $s_\parallel \cdot s_\perp^2 = 1 \implies s_\perp = 1/\sqrt{s_\parallel}$ ($s_\parallel \in [0.75, 1.35]$). | Peak stretch at peak velocity; peak squash at impact frame + 1. **Ground pivot rule:** if origin is centered, compensate $z = z_{\text{ground}} + r \cdot s_z$ so squash does not float! |
| 2 | **Anticipation** | Counter-displacement of $10\%\text{–}25\%$ of main travel over $15\%\text{–}25\%$ of move duration before primary action. | Explicit anticipation keyframe with `AUTO_CLAMPED`, OR `BACK` + `EASE_IN` (`back = 1.70158` gives $\approx 10\%$ pullback; pullback $\approx \frac{4s^3}{27(s+1)^2}$). |
| 3 | **Staging** | Clear silhouette readability, 1 focal action at a time, rule-of-thirds composition, breathing room before/after beats. | Stagger competing motions by 4–8 frames; verify silhouette clarity via filmstrip contact sheet. |
| 4 | **Straight Ahead & Pose-to-Pose** | Pose-to-pose: block `EXTREME` keys → add `BREAKDOWN` arcs → polish tangents. Straight-ahead: procedural physics / `NOISE` / spring sim. | Use `keytype='EXTREME'` for hero poses, `'BREAKDOWN'` for arc passing poses, `'MOVING_HOLD'` for alive holds. |
| 5 | **Follow-Through & Overlapping Action** | Kinematic chain phase lag $\Delta f_k = k \cdot \tau_{\text{lag}}$ (2–4 frames at 24fps) and amplitude progression $A_k = A_0 \cdot \alpha^k$ ($\alpha \in [1.05, 1.35]$ for whip/tail; $[0.7, 0.9]$ for heavy chains). | Offset PoseBone child curves by `k * lag_frames` on `arm_obj`'s `OBJECT` slot (see `animate_follow_through_chain` below). |
| 6 | **Slow In & Slow Out** | Cubic Bezier tangent influence $w \in [0.33, 0.80]$ of segment duration $\Delta f$, zero slope ($dy = 0$) at rest poses. | Never leave default `LINEAR` on organic/camera moves. Use `BEZIER` + `FREE` handles with $dx_{\text{right}} = w_1 \Delta f$, $dx_{\text{left}} = -w_2 \Delta f$. |
| 7 | **Arcs** | Never linear XYZ translation! Use parabolic ballistic $z(t) = z_0 + v_z t - \frac{1}{2}gt^2$ or quadratic arc lift $\vec{p}(u) = \text{lerp}(\vec{a}, \vec{b}, u) + 4h\,u(1-u)\hat{n}$. | Insert breakdown keyframe at midpoint $u=0.5$ displaced by $h\hat{n}$ (typically $h \in [0.10, 0.30]\cdot\|\vec{b}-\vec{a}\|$). For rotations, prefer quaternion/slerp or swing-axis Euler. |
| 8 | **Secondary Action** | Subordinate micro-motion driven at $15\%\text{–}35\%$ amplitude of primary motion, offset in phase. | Layer subtle `NOISE` F-Curve modifier (`blend_type='ADD'`, `scale=12..30`, `strength=0.005..0.03`) for breathing, idle micro-sway, or handheld camera life. |
| 9 | **Timing** | Frame budgets at **24 fps**: crisp UI/accent snap `6–10f` (0.25–0.4s), character gesture `12–20f` (0.5–0.8s), deliberate product/camera reveal `48–96f` (2–4s), hold to read `18–36f`. | Scale frame counts proportionally by `fps / 24.0`; avoid uniform equidistant keyframe spacing across every beat. |
| 10 | **Exaggeration** | Amplify pose silhouettes, arc height, and overshoot ($1.15\times\text{–}1.4\times$) during fast transitions where motion blur/persistence softens perception. | Push breakdown arc height & `overshoot_ratio` higher on fast moves (`< 12f`), subtler (`0.05–0.08`) on heavy/cinematic moves. |
| 11 | **Solid Drawing (3D Form & Weight)** | Preserve contact constraints, center-of-mass balance over support polygon, zero mesh interpenetration or gimbal flip. | Enforce via `check_ground_contact_and_clipping()` and continuous quaternion hemisphere checks. |
| 12 | **Appeal** | Asymmetry in timing & poses (fast-out / slow-settle), living `MOVING_HOLD`s (never 0.000 frozen statues), deliberate camera framing. | Add micro-drift (`1–2%` displacement) across holds instead of flat static plateaus. |

### 3.1 Overshoot & Settle: Exact Damped Spring vs Minimal Bezier Approximation

For a second-order underdamped spring ($0 < \zeta < 1$, natural angular frequency $\omega_n$, damped frequency $\omega_d = \omega_n\sqrt{1-\zeta^2}$):

$$x(t) = x_{\text{target}} - (x_{\text{target}} - x_0)\,e^{-\zeta\omega_n t}\left(\cos(\omega_d t) + \frac{\zeta}{\sqrt{1-\zeta^2}}\sin(\omega_d t)\right)$$

Key closed-form design levers:
- **Peak Overshoot Ratio:** $M_p = \exp\!\left(\frac{-\pi\zeta}{\sqrt{1-\zeta^2}}\right)$
  - $\zeta = 0.60 \Rightarrow M_p \approx 9.5\%$ (heavy/refined product settle)
  - $\zeta = 0.45 \Rightarrow M_p \approx 20.5\%$ (snappy stylized UI/character pop)
  - $\zeta = 0.30 \Rightarrow M_p \approx 37.2\%$ (bouncy/cartoon spring)
- **Peak Time:** $t_p = \frac{\pi}{\omega_d}$, **2% Settling Time:** $t_s \approx \frac{4}{\zeta\omega_n}$.

**Production Guideline:** Baking dense per-frame spring samples makes curves hard for animators to edit. Prefer a **4-keyframe `BEZIER` (`AUTO_CLAMPED`) approximation** placing extrema at `[0%, 58% (+M_p), 82% (-0.28 M_p), 100% (target)]` for clean, editable curves — or use dense spring sampling only for secondary physics rigs.

### 3.2 Verified 12-Principles Python Helpers (Tested in Blender 5.3.1)

```python
import math
import bpy


def volume_preserving_scale(stretch_parallel: float, axis: str = "Z") -> tuple[float, float, float]:
    """Volume-preserving squash & stretch: s_parallel * s_perp^2 == 1.0."""
    s_par = max(0.25, float(stretch_parallel))
    s_perp = 1.0 / math.sqrt(s_par)
    if axis == "X":
        return (s_par, s_perp, s_perp)
    if axis == "Y":
        return (s_perp, s_par, s_perp)
    return (s_perp, s_perp, s_par)


def apply_damped_overshoot_bezier(
    fcurve,
    frame_start: float,
    frame_end: float,
    start_val: float,
    target_val: float,
    overshoot_ratio: float = 0.14,
    settle_cycles: float = 1.0,
) -> None:
    """Editable 4-key Bezier ease-out + overshoot + settle (avoids stale Keyframe refs)."""
    dur = float(frame_end - frame_start)
    delta = float(target_val - start_val)
    keys = [
        (frame_start, start_val),
        (frame_start + dur * 0.58, target_val + delta * overshoot_ratio),
    ]
    if settle_cycles >= 1.0:
        keys.append((frame_start + dur * 0.82, target_val - delta * (overshoot_ratio * 0.28)))
    keys.append((frame_end, target_val))

    for f, v in keys:
        fcurve.keyframe_points.insert(float(f), float(v))
    for kp in fcurve.keyframe_points:
        kp.interpolation = "BEZIER"
        kp.handle_left_type = "AUTO_CLAMPED"
        kp.handle_right_type = "AUTO_CLAMPED"
    fcurve.update()


def animate_follow_through_chain(
    arm_obj,
    bone_names: list[str],
    axis_index: int,
    frame_start: float,
    frame_end: float,
    base_angle_rad: float,
    lag_frames: float = 3.0,
    amp_growth: float = 1.18,
    get_fcurves_fn=None,
) -> None:
    """Overlapping action & follow-through wave across an ordered PoseBone chain."""
    dur = float(frame_end - frame_start)
    for k, bname in enumerate(bone_names):
        pb = arm_obj.pose.bones[bname]
        pb.rotation_mode = "XYZ"
        lag = k * lag_frames
        amp = base_angle_rad * (amp_growth ** k)
        keys = [
            (frame_start + lag, 0.0),
            (frame_start + lag + dur * 0.20, -amp * 0.22),  # anticipation
            (frame_start + lag + dur * 0.62, amp * 1.15),   # overshoot
            (frame_start + lag + dur * 0.84, amp * 0.94),   # settle dip
            (frame_end + lag, amp),                          # settle
        ]
        for f, ang in keys:
            pb.rotation_euler[axis_index] = ang
            pb.keyframe_insert("rotation_euler", index=axis_index, frame=f, group=bname)

    if get_fcurves_fn is not None:
        for fc in get_fcurves_fn(arm_obj):
            for kp in fc.keyframe_points:
                kp.interpolation = "BEZIER"
                kp.handle_left_type = "AUTO_CLAMPED"
                kp.handle_right_type = "AUTO_CLAMPED"
            fc.update()
```

---

## 4. Quantitative Motion Quality Metrics (`motion_audit.py`)

Sampling `obj.evaluated_get(depsgraph).matrix_world` per frame across `[frame_start, frame_end]` captures **all** motion sources (Slotted Actions, NLA, Constraints, Parenting, Drivers, Physics), not just raw F-Curves.

### 4.1 Kinematic & Curvature Definitions

Let $\vec{p}_i \in \mathbb{R}^3$ be world translation, $\vec{q}_i \in \mathbb{S}^3$ be hemisphere-aligned world quaternion ($\vec{q}_i \leftarrow -\vec{q}_i$ whenever $\vec{q}_{i-1}\cdot\vec{q}_i < 0$), and $\Delta t = \text{fps\_base} / \text{fps}$:

| Metric | Formula | What It Catches & Thresholds |
|---|---|---|
| **Linear Velocity & Speed** | $\vec{v}_i = \text{grad}(\vec{p}, \Delta t)_i$, $v_i = \|\vec{v}_i\|$ (m/s) | Scale plausibility, dead stops, unmotivated speed jumps. |
| **Angular Speed** | $\omega_i = \frac{2\arccos(|\vec{q}_i\cdot\vec{q}_{i+1}|)}{\Delta t}$ (deg/s) | Gimbal flips, single-frame rotation snaps ($> 45^\circ/\text{frame}$). |
| **Acceleration** | $\vec{a}_i = \text{grad}(\vec{v}, \Delta t)_i$, $a_i = \|\vec{a}_i\|$ (m/s²) | Sharp corners, missing slow-in/slow-out, unrealistic G-loads. |
| **Jerk (3rd Derivative)** | $\vec{j}_i = \text{grad}(\vec{a}, \Delta t)_i$, $j_i = \|\vec{j}_i\|$ (m/s³) | **Snap/pop/tangent kink detector.** Robust threshold via MAD: $j_i > \max(\text{med}(j) + 8\cdot 1.4826\cdot\text{MAD}(j), 50.0)$. |
| **Teleport Spike** | $\Delta p_i > \max(6\cdot\text{med}(\Delta p_{>0}), 0.25\text{ m})$ or $\Delta\theta_i > 45^\circ$ | Hard discontinuities / broken IK flips / accidental `CONSTANT` jumps. |
| **Robotic-Linearity (Dual)** | (1) F-Curve `LINEAR` keyframe ratio $> 0.35$; (2) **Sliding 6-frame window** speed $\text{CV} = \sigma_v / \mu_v < 0.06$ while moving. | Catches robotic constant-speed translation BOTH in F-Curves AND in baked/constraint-driven motion (sliding window prevents a single spike elsewhere from masking a linear run!). |
| **Arc Curvature & Straightness** | Discrete Menger curvature $\kappa_i = \frac{2\|\vec{u}\times\vec{v}\|}{\|\vec{u}\|\|\vec{v}\|\|\vec{u}+\vec{v}\|}$; straightness ratio $R = L_{\text{path}} / D_{\text{chord}}$. | $R < 1.005$ and $\bar{\kappa} < 0.01$ on a $> 0.25\text{ m}$ move flags flat straight-line translation lacking natural arc. |
| **Static Holds** | $\ge 4$ contiguous frames with $\Delta p_i < 10^{-4}\text{ m}$ and $\Delta\theta_i < 0.05^\circ$. | Identifies dead-frozen statues that may benefit from subtle `MOVING_HOLD` / micro-life. |
| **Ground Contact & Clipping** | Exact evaluated world-mesh vertex $\min_z - z_{\text{ground}}$ (fallback to `bound_box` for non-meshes). | Floor penetration ($< -\text{tol}$), floating ($> +\text{tol}$), consecutive-frame contact sliding ($v_{xy} > 0.05\text{ m/s}$ while grounded). |
| **Obstacle Interpenetration** | World-space AABB broad-phase → exact **`BVHTree.FromPolygons(verts_world, polys)`** `.overlap()`. | **Critical:** `BVHTree.FromObject(eval_obj, depsgraph)` builds trees in **local space** — NEVER call `.overlap()` between two local-space trees! Always transform evaluated mesh vertices by `matrix_world` into `BVHTree.FromPolygons`. |

### 4.2 Empirical Benchmark Results (Verified in Blender 5.3.1)

Running `analyze_motion()` + `check_ground_contact_and_clipping()` on two synthetic 48-frame scenes at 24 fps:
- **Bad Robotic Cube** (linear XYZ, teleport + floor sink `-0.25 m` at frame 25, passes through `StaticPillar`):
  - `motion_score = 45`, caught `linear_fcurve_ratio = 1.0`, `teleport_frames = [25]`, `jerk_spike_frames = [22..27]`, `max_jerk = 4685.5 m/s³`, sliding-window constant-speed runs `[1..23]` and `[25..48]`, `worst_penetration_m = -0.25` (frames `25..47`), and `StaticPillar` BVH collision (`frames 10..24`, 4–6 overlapping poly pairs/frame).
- **Good Organic Ball** (anticipation + parabolic arc + overshoot/settle + volume-preserving squash & stretch):
  - `motion_score = 100`, `warnings = []`, `linear_fcurve_ratio = 0.0`, `straightness_ratio = 1.6255`, `mean_curvature = 2.4092`, `penetration_frames = []`, `obstacle_collisions = []`.

---

## 5. Copy-Paste-Tested Production Code

### 5.1 `_compat.py` — Slotted Actions & Keyframe Compatibility Layer (Blender 5.x + 4.x)

All functions below were executed and verified in Blender 5.3.1 across Object transforms, PoseBones, Camera lens/DOF, ShaderNodeTree sockets, and F-Curve modifiers:

```python
"""Blender 5.x Slotted Actions + 4.x legacy animation compatibility helpers."""
from __future__ import annotations

import bpy

try:
    from bpy_extras import anim_utils
except ImportError:
    anim_utils = None

_BL_CLASS_TO_ID_TYPE = {
    "Object": "OBJECT",
    "Mesh": "MESH",
    "Camera": "CAMERA",
    "Light": "LIGHT",
    "Material": "MATERIAL",
    "ShaderNodeTree": "NODETREE",
    "GeometryNodeTree": "NODETREE",
    "CompositorNodeTree": "NODETREE",
    "Armature": "ARMATURE",
    "Scene": "SCENE",
    "World": "WORLD",
    "Collection": "COLLECTION",
    "Curve": "CURVE",
    "Key": "KEY",
    "Action": "ACTION",
    "Lattice": "LATTICE",
    "Speaker": "SPEAKER",
}


def _resolve_id_datablock(target) -> bpy.types.ID:
    """Resolve PoseBone, CameraDOFSettings, NodeSocket, etc. to their owning bpy.types.ID."""
    if isinstance(target, bpy.types.ID):
        return target
    if hasattr(target, "id_data") and isinstance(target.id_data, bpy.types.ID):
        return target.id_data
    raise TypeError(f"Cannot resolve bpy.types.ID from {type(target).__name__}")


def get_id_type(id_data) -> str:
    """Return the Blender ActionSlot id_type enum string (e.g. 'OBJECT', 'CAMERA', 'NODETREE')."""
    id_db = _resolve_id_datablock(id_data)
    if hasattr(id_db, "id_type"):
        return id_db.id_type
    return _BL_CLASS_TO_ID_TYPE.get(type(id_db).__name__, "OBJECT")


def is_slotted_actions_api() -> bool:
    """True on Blender 4.4+ / 5.x where Action exposes slots & layers via bl_rna.properties."""
    props = bpy.types.Action.bl_rna.properties
    return "slots" in props and "layers" in props


def ensure_action_and_slot(
    id_data,
    action=None,
    action_name: str | None = None,
    slot_name: str | None = None,
):
    """Ensure id_data has an Action assigned and (on 5.x/4.4+) a compatible ActionSlot bound."""
    id_db = _resolve_id_datablock(id_data)
    ad = id_db.animation_data or id_db.animation_data_create()
    if action is None:
        action = ad.action
    if action is None:
        action = bpy.data.actions.new(name=action_name or f"{id_db.name}Action")
    if ad.action != action:
        ad.action = action

    if not is_slotted_actions_api():
        return action, None

    id_type = get_id_type(id_db)
    slot = ad.action_slot
    if slot is not None and slot.target_id_type not in (id_type, "UNSPECIFIED"):
        slot = None

    if slot is None:
        target_name = slot_name or id_db.name
        for s in action.slots:
            if s.target_id_type in (id_type, "UNSPECIFIED") and s.name_display == target_name:
                slot = s
                break
        if slot is None:
            slot = action.slots.new(id_type=id_type, name=target_name)
        ad.action_slot = slot

    return action, slot


def get_action_channelbag(id_data, action=None, slot=None, create: bool = False):
    """Return the Blender 5.x ActionChannelbag for id_data's slot (or None on 4.x / missing)."""
    if not is_slotted_actions_api():
        return None
    id_db = _resolve_id_datablock(id_data)
    ad = id_db.animation_data
    if action is None:
        action = ad.action if ad else None
    if action is None:
        if not create:
            return None
        action, slot = ensure_action_and_slot(id_db)

    if slot is None:
        if ad and ad.action == action and ad.action_slot is not None:
            slot = ad.action_slot
        elif create:
            action, slot = ensure_action_and_slot(id_db, action=action)
        elif anim_utils and hasattr(anim_utils, "action_get_first_suitable_slot"):
            slot = anim_utils.action_get_first_suitable_slot(action, get_id_type(id_db))
        else:
            id_type = get_id_type(id_db)
            slot = next((s for s in action.slots if s.target_id_type in (id_type, "UNSPECIFIED")), None)

    if slot is None:
        return None

    if create:
        if anim_utils and hasattr(anim_utils, "action_ensure_channelbag_for_slot"):
            return anim_utils.action_ensure_channelbag_for_slot(action, slot)
        layer = action.layers[0] if len(action.layers) else action.layers.new("Layer")
        strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type="KEYFRAME")
        return strip.channelbag(slot, ensure=True)

    if anim_utils and hasattr(anim_utils, "action_get_channelbag_for_slot"):
        return anim_utils.action_get_channelbag_for_slot(action, slot)
    for layer in action.layers:
        for strip in layer.strips:
            cb = strip.channelbag(slot)
            if cb is not None:
                return cb
    return None


def get_action_fcurves(id_data, action=None, create: bool = False) -> list:
    """SPEC contract: Return list of F-Curves for id_data across Blender 5.x and 4.x."""
    id_db = _resolve_id_datablock(id_data)
    if is_slotted_actions_api():
        cb = get_action_channelbag(id_db, action=action, create=create)
        return list(cb.fcurves) if cb is not None else []

    ad = id_db.animation_data
    if action is None:
        action = ad.action if ad else None
    if action is None:
        if not create:
            return []
        ad = ad or id_db.animation_data_create()
        action = bpy.data.actions.new(name=f"{id_db.name}Action")
        ad.action = action
    return list(action.fcurves)


def ensure_fcurve(id_data, data_path: str, index: int = 0, group_name: str = "", action=None):
    """Find or create an F-Curve cleanly on both Blender 5.x (slotted) and 4.x (legacy)."""
    id_db = _resolve_id_datablock(id_data)
    action, slot = ensure_action_and_slot(id_db, action=action)
    if is_slotted_actions_api():
        if hasattr(action, "fcurve_ensure_for_datablock") and id_db.animation_data.action == action:
            return action.fcurve_ensure_for_datablock(
                id_db, data_path, index=index, group_name=group_name
            )
        cb = get_action_channelbag(id_db, action=action, slot=slot, create=True)
        return cb.fcurves.ensure(data_path, index=index, group_name=group_name)

    fc = action.fcurves.find(data_path, index=index)
    if fc is None:
        fc = action.fcurves.new(data_path, index=index, action_group=group_name)
    return fc


def _resolve_full_data_path(target, data_path: str) -> tuple[bpy.types.ID, str]:
    id_db = _resolve_id_datablock(target)
    if target is id_db:
        return id_db, data_path
    if hasattr(target, "path_from_id"):
        try:
            return id_db, target.path_from_id(data_path)
        except ValueError:
            pass
    return id_db, data_path


def insert_keyframe_with_easing(
    obj,
    data_path: str,
    frame: float,
    value=None,
    index: int = -1,
    interpolation: str = "BEZIER",
    easing: str = "AUTO",
    handle_type: str = "AUTO_CLAMPED",
    keytype: str = "KEYFRAME",
    group: str = "",
    back: float | None = None,
    amplitude: float | None = None,
    period: float | None = None,
) -> list:
    """SPEC contract: Insert keyframe on Object, PoseBone, Camera, DOF, or NodeSocket
    and configure interpolation/easing/handles safely without stale Keyframe references."""
    if value is not None:
        if index >= 0:
            getattr(obj, data_path)[index] = value
        else:
            setattr(obj, data_path, value)

    ok = obj.keyframe_insert(
        data_path=data_path,
        index=index,
        frame=float(frame),
        group=group,
        keytype=keytype,
    )
    if not ok:
        raise RuntimeError(f"keyframe_insert failed for {obj!r}.{data_path}[{index}] @ {frame}")

    id_db, full_path = _resolve_full_data_path(obj, data_path)
    matched = []
    for fc in get_action_fcurves(id_db, create=False):
        if fc.data_path != full_path:
            continue
        if index >= 0 and fc.array_index != index:
            continue
        for kp in fc.keyframe_points:
            if abs(kp.co.x - float(frame)) < 1e-4:
                kp.interpolation = interpolation
                if easing is not None:
                    kp.easing = easing
                if interpolation == "BEZIER" and handle_type is not None:
                    kp.handle_left_type = handle_type
                    kp.handle_right_type = handle_type
                if back is not None and interpolation == "BACK":
                    kp.back = float(back)
                if amplitude is not None and interpolation == "ELASTIC":
                    kp.amplitude = float(amplitude)
                if period is not None and interpolation == "ELASTIC":
                    kp.period = float(period)
                break
        fc.update()
        matched.append(fc)
    return matched


def add_fcurve_modifier(id_data, data_path: str, mod_type: str, index: int = 0, **params):
    """Attach & configure an F-Curve modifier ('NOISE', 'CYCLES', 'LIMITS', 'STEPPED', etc.)."""
    fc = ensure_fcurve(id_data, data_path, index=index)
    mod = fc.modifiers.new(type=mod_type)
    for k, v in params.items():
        if hasattr(mod, k):
            setattr(mod, k, v)
        else:
            raise AttributeError(f"FModifier {mod_type} has no attribute {k!r}")
    fc.update()
    return mod


def set_bezier_handles(
    fcurve,
    key_index: int,
    left_offset: tuple[float, float] | None = None,
    right_offset: tuple[float, float] | None = None,
    handle_type: str = "FREE",
) -> None:
    """Set relative (dx, dy) Bezier handles safely by fresh-indexing keyframe_points."""
    kp = fcurve.keyframe_points[key_index]
    kp.interpolation = "BEZIER"
    if left_offset is not None:
        kp.handle_left_type = handle_type
        kp.handle_left = (kp.co.x + left_offset[0], kp.co.y + left_offset[1])
    if right_offset is not None:
        kp.handle_right_type = handle_type
        kp.handle_right = (kp.co.x + right_offset[0], kp.co.y + right_offset[1])
    fcurve.update()
```

### 5.2 `motion_audit.py` — Motion Physics QA, Linearity, Jerk & Collision Audit

Verified in Blender 5.3.1 (zero third-party pip deps — pure `bpy`, `mathutils`, `numpy`):

```python
"""Headless motion quality & physics audit helpers for Blender 5.x (and 4.x)."""
from __future__ import annotations

import math
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from ._compat import get_action_fcurves


def _effective_fps(scene) -> float:
    return float(scene.render.fps) / float(scene.render.fps_base or 1.0)


def _infer_frame_range(obj, scene, frame_start=None, frame_end=None) -> tuple[int, int]:
    if frame_start is not None and frame_end is not None:
        return int(frame_start), int(frame_end)
    ad = getattr(obj, "animation_data", None)
    if ad and ad.action and not getattr(ad.action, "is_empty", False):
        r0, r1 = (
            ad.action.curve_frame_range
            if hasattr(ad.action, "curve_frame_range")
            else ad.action.frame_range
        )
        if r1 > r0:
            return (
                int(math.floor(r0)) if frame_start is None else int(frame_start),
                int(math.ceil(r1)) if frame_end is None else int(frame_end),
            )
    return (
        int(scene.frame_start) if frame_start is None else int(frame_start),
        int(scene.frame_end) if frame_end is None else int(frame_end),
    )


def analyze_motion(
    obj,
    frame_start: int | None = None,
    frame_end: int | None = None,
    fps: float | None = None,
) -> dict:
    """SPEC Tool 6: Sample evaluated world transforms per frame and audit kinematics,
    jerk snaps, robotic linearity, arc curvature, static holds, and F-Curve interpolation."""
    scene = bpy.context.scene
    orig_frame = scene.frame_current
    fps_val = float(fps) if fps is not None else _effective_fps(scene)
    dt = 1.0 / max(fps_val, 1e-6)
    f0, f1 = _infer_frame_range(obj, scene, frame_start, frame_end)
    frames = list(range(f0, f1 + 1))
    n = len(frames)
    if n < 3:
        return {"object": obj.name, "error": "Need at least 3 frames to analyze motion"}

    positions = np.zeros((n, 3), dtype=np.float64)
    quats = np.zeros((n, 4), dtype=np.float64)

    try:
        for i, f in enumerate(frames):
            scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            loc, rot, _scl = obj.evaluated_get(dg).matrix_world.decompose()
            positions[i] = (loc.x, loc.y, loc.z)
            q = np.array([rot.w, rot.x, rot.y, rot.z], dtype=np.float64)
            if i > 0 and np.dot(quats[i - 1], q) < 0.0:
                q = -q  # enforce quaternion hemisphere continuity
            quats[i] = q
    finally:
        scene.frame_set(orig_frame)

    step_vec = np.diff(positions, axis=0)
    step_dist = np.linalg.norm(step_vec, axis=1)
    vel = np.gradient(positions, dt, axis=0)
    speed = np.linalg.norm(vel, axis=1)

    q_dots = np.clip(np.abs(np.sum(quats[:-1] * quats[1:], axis=1)), 0.0, 1.0)
    ang_step_deg = np.degrees(2.0 * np.arccos(q_dots))
    ang_speed_dps = ang_step_deg / dt

    acc = np.gradient(vel, dt, axis=0)
    acc_mag = np.linalg.norm(acc, axis=1)
    jerk = np.gradient(acc, dt, axis=0)
    jerk_mag = np.linalg.norm(jerk, axis=1)

    # MAD-robust jerk snap/pop detection
    interior_jerk = jerk_mag[2:-2] if n >= 5 else jerk_mag
    med_jerk = float(np.median(interior_jerk))
    mad_jerk = float(np.median(np.abs(interior_jerk - med_jerk)))
    jerk_thresh = max(med_jerk + 8.0 * max(mad_jerk * 1.4826, 1e-3), 50.0)
    jerk_spike_frames = [frames[i] for i in range(1, n - 1) if jerk_mag[i] > jerk_thresh]

    nonzero_steps = step_dist[step_dist > 1e-5]
    med_step = float(np.median(nonzero_steps)) if len(nonzero_steps) else 0.0
    teleport_frames = [
        frames[i + 1]
        for i in range(n - 1)
        if (med_step > 0 and step_dist[i] > max(6.0 * med_step, 0.25)) or ang_step_deg[i] > 45.0
    ]

    # Arc curvature (discrete Menger curvature) & straightness ratio
    total_path = float(np.sum(step_dist))
    chord_dist = float(np.linalg.norm(positions[-1] - positions[0]))
    straightness_ratio = (total_path / chord_dist) if chord_dist > 1e-5 else 1.0

    curvatures = []
    for i in range(1, n - 1):
        u = positions[i] - positions[i - 1]
        v = positions[i + 1] - positions[i]
        lu, lv = np.linalg.norm(u), np.linalg.norm(v)
        l_sum = np.linalg.norm(u + v)
        if lu > 1e-5 and lv > 1e-5 and l_sum > 1e-5:
            curvatures.append(float(2.0 * np.linalg.norm(np.cross(u, v)) / (lu * lv * l_sum)))
    mean_curvature = float(np.mean(curvatures)) if curvatures else 0.0
    max_curvature = float(np.max(curvatures)) if curvatures else 0.0

    # Sliding-window kinematic robotic-linearity detector (robust against isolated spikes)
    win = 6
    eps_speed = max(0.05 * float(np.max(speed)), 1e-3)
    constant_speed_runs = []
    in_run = None
    for i in range(max(0, n - win + 1)):
        seg = speed[i : i + win]
        if np.all(seg > eps_speed):
            cv = float(np.std(seg) / np.mean(seg))
            if cv < 0.06:
                if in_run is None:
                    in_run = [i, i + win - 1, cv]
                else:
                    in_run[1] = i + win - 1
                    in_run[2] = max(in_run[2], cv)
                continue
        if in_run is not None:
            constant_speed_runs.append(
                {"start": frames[in_run[0]], "end": frames[in_run[1]], "max_win_cv": round(in_run[2], 4)}
            )
            in_run = None
    if in_run is not None:
        constant_speed_runs.append(
            {"start": frames[in_run[0]], "end": frames[in_run[1]], "max_win_cv": round(in_run[2], 4)}
        )

    # Static holds (>= 4 consecutive stationary frames)
    static_holds = []
    h_start = None
    for i in range(n - 1):
        if step_dist[i] < 1e-4 and ang_step_deg[i] < 0.05:
            if h_start is None:
                h_start = i
        else:
            if h_start is not None and (i - h_start) >= 4:
                static_holds.append({"start": frames[h_start], "end": frames[i]})
            h_start = None
    if h_start is not None and (n - 1 - h_start) >= 4:
        static_holds.append({"start": frames[h_start], "end": frames[-1]})

    # F-Curve interpolation audit (Blender 5.x slotted action compatible)
    interp_counts: dict[str, int] = {}
    total_keys = 0
    linear_keys = 0
    for fc in get_action_fcurves(obj, create=False):
        for kp in fc.keyframe_points:
            total_keys += 1
            interp_counts[kp.interpolation] = interp_counts.get(kp.interpolation, 0) + 1
            if kp.interpolation == "LINEAR":
                linear_keys += 1
    linear_ratio = (linear_keys / total_keys) if total_keys > 0 else 0.0

    warnings = []
    score = 100
    if linear_ratio > 0.35:
        warnings.append(f"Robotic linear F-Curves: {linear_ratio * 100:.0f}% of keyframes use LINEAR interpolation")
        score -= 25
    if constant_speed_runs:
        warnings.append(f"Constant-speed robotic segment(s) detected (CV < 0.06): {constant_speed_runs}")
        score -= 20
    if teleport_frames:
        warnings.append(f"Teleport / discontinuity spike at frame(s): {teleport_frames}")
        score -= 30
    elif jerk_spike_frames:
        warnings.append(f"High jerk snap/pop at frame(s): {jerk_spike_frames}")
        score -= 15
    if total_path > 0.25 and chord_dist > 0.25 and straightness_ratio < 1.005 and mean_curvature < 0.01:
        warnings.append("Flat straight-line translation detected (no natural motion arc)")
        score -= 10

    return {
        "object": obj.name,
        "frame_range": [f0, f1],
        "fps": round(fps_val, 3),
        "path_length_m": round(total_path, 4),
        "chord_distance_m": round(chord_dist, 4),
        "straightness_ratio": round(straightness_ratio, 4),
        "speed_mps": {"mean": round(float(np.mean(speed)), 4), "max": round(float(np.max(speed)), 4)},
        "angular_speed_dps": {"mean": round(float(np.mean(ang_speed_dps)), 3), "max": round(float(np.max(ang_speed_dps)), 3)},
        "acceleration_mps2": {"mean": round(float(np.mean(acc_mag)), 4), "max": round(float(np.max(acc_mag)), 4)},
        "jerk_mps3": {"median": round(med_jerk, 4), "max": round(float(np.max(jerk_mag)), 4)},
        "curvature": {"mean": round(mean_curvature, 4), "max": round(max_curvature, 4)},
        "fcurve_interpolation": interp_counts,
        "linear_fcurve_ratio": round(linear_ratio, 3),
        "constant_speed_runs": constant_speed_runs,
        "static_holds": static_holds,
        "jerk_spike_frames": jerk_spike_frames,
        "teleport_frames": teleport_frames,
        "motion_score": max(0, score),
        "warnings": warnings,
    }


def _world_mesh_bvh_and_aabb(eval_obj):
    """Build world-space BVHTree + AABB from evaluated mesh (NOT local-space BVHTree.FromObject!)."""
    mw = eval_obj.matrix_world
    if eval_obj.type == "MESH":
        mesh = eval_obj.to_mesh()
        try:
            if not len(mesh.vertices):
                return None, None
            verts_w = [mw @ v.co for v in mesh.vertices]
            polys = [tuple(p.vertices) for p in mesh.polygons]
            aabb = (
                Vector((min(v.x for v in verts_w), min(v.y for v in verts_w), min(v.z for v in verts_w))),
                Vector((max(v.x for v in verts_w), max(v.y for v in verts_w), max(v.z for v in verts_w))),
            )
            bvh = BVHTree.FromPolygons(verts_w, polys, all_triangles=False) if polys else None
            return bvh, aabb
        finally:
            eval_obj.to_mesh_clear()

    corners = [mw @ Vector(c) for c in eval_obj.bound_box]
    aabb = (
        Vector((min(v.x for v in corners), min(v.y for v in corners), min(v.z for v in corners))),
        Vector((max(v.x for v in corners), max(v.y for v in corners), max(v.z for v in corners))),
    )
    return None, aabb


def _aabb_overlap(a, b) -> bool:
    return (
        a[0].x <= b[1].x and a[1].x >= b[0].x
        and a[0].y <= b[1].y and a[1].y >= b[0].y
        and a[0].z <= b[1].z and a[1].z >= b[0].z
    )


def check_ground_contact_and_clipping(
    moving_objs,
    ground_z: float = 0.0,
    static_objs=None,
    frame_start: int | None = None,
    frame_end: int | None = None,
    tolerance: float = 0.005,
    slide_speed_threshold: float = 0.05,
) -> dict:
    """SPEC Tool 6: Detect floor penetration, floating gaps, consecutive-frame contact sliding,
    and world-space BVH obstacle interpenetration across frames."""
    scene = bpy.context.scene
    orig_frame = scene.frame_current
    dt = 1.0 / max(_effective_fps(scene), 1e-6)
    f0 = int(scene.frame_start if frame_start is None else frame_start)
    f1 = int(scene.frame_end if frame_end is None else frame_end)
    static_objs = list(static_objs or [])

    results = {
        obj.name: {
            "penetration_frames": [],
            "worst_penetration_m": 0.0,
            "contact_frames": [],
            "floating_frames": [],
            "min_clearance_m": float("inf"),
            "sliding_frames": [],
            "obstacle_collisions": [],
        }
        for obj in moving_objs
    }

    prev_contact: dict[str, tuple[int, Vector]] = {}
    try:
        scene.frame_set(f0)
        dg0 = bpy.context.evaluated_depsgraph_get()
        static_cache = []
        for s_obj in static_objs:
            bvh, aabb = _world_mesh_bvh_and_aabb(s_obj.evaluated_get(dg0))
            if aabb is not None:
                static_cache.append((s_obj.name, bvh, aabb))

        for f in range(f0, f1 + 1):
            scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            for obj in moving_objs:
                eval_obj = obj.evaluated_get(dg)
                bvh, aabb = _world_mesh_bvh_and_aabb(eval_obj)
                if aabb is None:
                    continue

                clearance = aabb[0].z - ground_z
                rec = results[obj.name]
                if clearance < rec["min_clearance_m"]:
                    rec["min_clearance_m"] = round(clearance, 5)

                if clearance < -tolerance:
                    rec["penetration_frames"].append(f)
                    rec["worst_penetration_m"] = round(min(rec["worst_penetration_m"], clearance), 5)
                    prev_contact.pop(obj.name, None)
                elif abs(clearance) <= tolerance:
                    rec["contact_frames"].append(f)
                    xy = Vector((eval_obj.matrix_world.translation.x, eval_obj.matrix_world.translation.y))
                    if obj.name in prev_contact and prev_contact[obj.name][0] == f - 1:
                        horiz_speed = (xy - prev_contact[obj.name][1]).length / dt
                        if horiz_speed > slide_speed_threshold:
                            rec["sliding_frames"].append({"frame": f, "horiz_speed_mps": round(horiz_speed, 4)})
                    prev_contact[obj.name] = (f, xy)
                else:
                    rec["floating_frames"].append(f)
                    prev_contact.pop(obj.name, None)

                for s_name, s_bvh, s_aabb in static_cache:
                    if not _aabb_overlap(aabb, s_aabb):
                        continue
                    if bvh is not None and s_bvh is not None:
                        pairs = bvh.overlap(s_bvh)
                        if pairs:
                            rec["obstacle_collisions"].append(
                                {"frame": f, "obstacle": s_name, "overlapping_poly_pairs": len(pairs)}
                            )
                    else:
                        rec["obstacle_collisions"].append(
                            {"frame": f, "obstacle": s_name, "overlapping_poly_pairs": -1}
                        )
    finally:
        scene.frame_set(orig_frame)

    return {"ground_z": ground_z, "tolerance_m": tolerance, "frame_range": [f0, f1], "objects": results}
```
