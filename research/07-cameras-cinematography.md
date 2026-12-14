# Research Report 07/14 — Cameras, Framing & Cinematography in Blender 5.3.1

> **Target Runtime:** Blender `5.3.1` (Python `3.13.13`, built `2026-12-08`), with compatibility guidance for Blender `4.2–4.5`.  
> **Scope:** Production cinematography principles, empirically verified Blender 5.3.1 Camera / DOF / Constraint / Slotted-Action APIs, exact mathematical auto-framing solver, camera motion rigs, headless 2×2 look-dev audit contact-sheet compositing, and the complete implementation design spec for `skills/blender-production/tools/camera.py`.

---

## 1. Empirical Verification Summary (Blender 5.3.1)

All API behaviors, defaults, math conventions, and bundled package availability in this report were empirically verified via `/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup --python-expr "..."`.

### 1.1 Bundled Python 3.13.13 Image & Math Libraries

| Module | Available in Blender 5.3.1? | Version / Notes | Suitability for Headless Contact Sheets |
| :--- | :---: | :--- | :--- |
| `numpy` | **YES** | `2.3.4` | **Primary.** Fast array compositing, resizing, bitmap font rasterization, image QA metrics. |
| `OpenImageIO` | **YES** | `3.1.16.0` | Has `paste`, `resize`, `render_box`, `render_line`, `over`, **BUT `render_text` FAILS**: `"OpenImageIO was not compiled with FreeType for font rendering"`. Also not guaranteed across all Blender 4.x builds. |
| `bpy.data.images` | **YES** | Built-in | **Primary I/O.** Universal across Blender 4.x & 5.x via `foreach_get` / `foreach_set` + `img.save()`. |
| `PIL` / `Pillow` | **NO** | `ModuleNotFoundError` | Unavailable in factory Blender. Never import. |
| `cv2` / `scipy` / `matplotlib` / `imageio` / `skimage` | **NO** | `ModuleNotFoundError` | Unavailable in factory Blender. Never import. |
| `gpu` (`GPUOffScreen`) | **NO (headless)** | `SystemError: GPU functions for drawing requires the gpu module to be initialized` | Fails in `--background`. Do not use for offscreen rendering/labels. |
| `blf` | Partial | `blf.dimensions(0, 'TEST')` returns dummy `(4.0, 1.0)` without GPU context | Cannot draw to pixels in `--background`. |
| `zlib` / `struct` | **YES** | Python stdlib | Optional fallback PNG encoder if needed, though `bpy.data.images.save()` is cleaner. |

### 1.2 Empirically Verified Blender 5.3.1 Camera, DOF & Animation Traps

1. **`cam.data.angle_x` and `cam.data.angle_y` IGNORE scene render aspect ratio!**
   - Empirically verified on `1920×1080` (`16:9`), `lens=50mm`, `sensor_width=36mm`, `sensor_height=24mm`, `sensor_fit='AUTO'`:
     - `cam.data.angle_x` reports `39.598°`, `cam.data.angle_y` reports `26.991°` (raw 3:2 sensor angles).
     - Actual rendered FOV from `cam.data.view_frame(scene=scene)` is **`vf_fov_x = 39.598°`, `vf_fov_y = 22.895°`**!
   - On portrait `1080×1920` (`9:16`) with `sensor_fit='AUTO'`:
     - `angle_x`/`angle_y` still report `39.598°`/`26.991°`, while actual rendered FOVs are **`vf_fov_x = 22.895°`, `vf_fov_y = 39.598°`** (`AUTO` fits `sensor_width` to the **longest** dimension, even when vertical!).
   - **Rule:** Never read `angle_x`/`angle_y` for framing math. Always derive effective `tan_half_x`, `tan_half_y` from `cam.data.view_frame(scene=scene)` (or the exact `sensor_fit` + `aspect` formula in §4.1).

2. **`shift_x` and `shift_y` are normalized to the FITTED (longest in `AUTO`) dimension, NOT independently to width and height!**
   - Empirically verified on `1920×1080` (`aspect = 1.7778`), `sensor_fit='AUTO'`:
     - `shift_x = +0.10` shifts origin in NDC by `dx = -0.100000` (10% of frame width).
     - `shift_y = +0.10` shifts origin in NDC by `dy = -0.177778 = -0.10 * aspect` (**17.78%** of frame height, NOT 10%!).
   - Sign convention: positive `shift_x` shifts the frustum right → **subject moves LEFT** (`ndc.x` decreases); positive `shift_y` shifts the frustum up → **subject moves DOWN** (`ndc.y` decreases).

3. **`action.fcurves` is REMOVED in Blender 5.3.1 (`hasattr(act, "fcurves") == False`).**
   - Blender 5.x uses **Slotted Actions**: `action.layers[0].strips[0].channelbag(slot).fcurves`, with official helpers in `bpy_extras.anim_utils` (`action_get_channelbag_for_slot`, `action_ensure_channelbag_for_slot`, `animdata_get_channelbag_for_assigned_slot`).
   - Camera transform properties (`location`, `rotation_euler`) live on an `id_type='OBJECT'` slot (`cam_obj.animation_data`), while optical properties (`lens`, `shift_x`, `shift_y`, `dof.focus_distance`, `dof.aperture_fstop`) live on an `id_type='CAMERA'` slot (`cam_obj.data.animation_data`). Both slots can share a **single** `Action` datablock cleanly!

4. **`FModifierNoise.blend_type` defaults to `'REPLACE'`.**
   - Adding a `NOISE` modifier to an animated camera curve without setting `mod.blend_type = 'ADD'` **wipes out the entire orbit/dolly animation** and replaces it with zero-centered jitter!
   - Blender 5.3.1 `FModifierNoise` also exposes `lacunarity` (`2.0`), `roughness` (`0.5`), `depth` (`0`), `use_legacy_noise` (`False`).

5. **`DAMPED_TRACK` defaults to `track_axis='TRACK_Y'`, whereas `TRACK_TO` defaults to `track_axis='TRACK_NEGATIVE_Z'`.**
   - Blender cameras look down local `-Z` with `+Y` up. Always explicitly set `track_axis = 'TRACK_NEGATIVE_Z'` (and `up_axis = 'UP_Y'` for `TRACK_TO`).

6. **`bpy.data.images.save_render()` DOUBLE-APPLIES AgX color management!**
   - Empirically verified under `AgX - Medium High Contrast`: saving an already-sRGB pixel buffer via `img.save_render()` crushed `[0.2, 0.2, 0.8]` into `[0.09, 0.294, 0.765]` and `[0.8, 0.2, 0.2]` into `[0.792, 0.149, 0.082]`.
   - Using `img.filepath_raw = path; img.file_format = 'PNG'; img.save()` preserves exact pixel values (`0.000` drift).
   - Also note pixel row order: `bpy.data.images` stores rows **bottom-to-top** (`row 0 = bottom`), while `OpenImageIO` and standard 2D screen coordinates are **top-to-bottom** (`row 0 = top`).

7. **`dof.focus_object` overrides `dof.focus_distance`.**
   - Whenever `cam.data.dof.focus_object` is non-`None`, Cycles and EEVEE ignore `dof.focus_distance`. Before animating numeric rack focus (`dof.focus_distance`), always clear `cam.data.dof.focus_object = None`.

8. **Cycles `aperture_ratio > 1.0` produces tall vertical oval bokeh (2× anamorphic look).**
   - Empirically verified in Cycles 5.3.1: `aperture_ratio = 2.0` elongates out-of-focus bokeh **vertically** (`height > width`), matching desqueezed 2× anamorphic cinema glass.

---

## 2. Production Cinematography & Real-World Optics

### 2.1 Focal Length Visual Psychology (36mm Full-Frame Equivalent)

Focal length does **not** directly distort perspective—**camera distance** does—but choosing a focal length to achieve the same framing forces the camera closer or further, radically changing spatial compression, foreshortening, and emotional distance:

| Focal Range (36mm FF) | Horizontal FOV (16:9) | Visual Psychology & Perspective | Primary Production Uses | Pitfalls to Avoid |
| :--- | :---: | :--- | :--- | :--- |
| **18–24mm** (Ultra-Wide / Wide) | `90°–73.7°` | Dramatic spatial expansion, towering verticals, strong foreground-to-background separation, immersive architectural volume. | Architecture interiors/exteriors, hero low-angle monuments, sweeping establishing environments, cramped spaces. | Severe perspective keystoning if pitched up/down (fix with `shift_y`!); edge stretching on spheres/products near frame borders. |
| **28–35mm** (Cinema Wide / Storytelling) | `65.5°–54.4°` | Natural environmental storytelling: subject clearly anchored inside its world without extreme distortion. Classic cinema master-shot lens (Deakins, Spielberg). | Editorial scenes, room vignettes, diorama hero shots, handheld/walkthrough shots, vehicles in environment. | Still slightly exaggerates foreground noses/protrusions at close range (<1.5 m). |
| **50mm** (Normal / Human Eye) | `39.6°` | Neutral, honest, unforced perspective matching human foveal perception. Balanced depth cues without theatrical exaggeration or flat compression. | Default hero inspection, tabletop scenes, character medium shots, look-dev turntable standard. | Can feel slightly "clinical" or ordinary if lighting and composition lack strong contrast/layering. |
| **85–105mm** (Portrait / Product Hero) | `23.9°–19.5°` | Flattering perspective compression: parallel lines approach clean orthogonality, silhouettes read crisply, backgrounds melt smoothly into bokeh. | **Hero product renders** (watches, headphones, bottles, industrial design), portraits, furniture studio shots, clean look-dev close-ups. | Needs generous camera distance (watch room walls behind camera clipping the view!). |
| **135–200mm** (Telephoto Compression) | `15.2°–10.3°` | Strong planar compression ("stacked layers"), architectural facades flatten into graphic geometry, extreme subject isolation. | Luxury automotive 3/4 profiles, architectural elevation details, distant skyline compression, silhouette drama. | Very shallow DOF at wide apertures—stop down to `f/5.6–f/11` to keep full hero sharp. |
| **100–135mm Macro** (Close-Up Detail) | `20.4°–15.2°` | High magnification with comfortable working distance so camera doesn't shadow the subject; reveals bevel micro-highlights, fabric weave, brushed metal grain. | Audit View 2 (Close-Up Material/Bevel Detail), jewelry, watch dials, culinary textures. | At `<0.5 m` focus distance, DOF collapses to millimeters—use **`f/8–f/16`** unless stylized razor-thin bokeh is explicitly desired! |

### 2.2 Sensor Formats (`sensor_width` / `sensor_height`)

Blender's default `sensor_width = 36.0 mm`, `sensor_height = 24.0 mm` matches **Full-Frame 35mm photography** (the universal focal-length reference standard). Standardizing `camera.py` on `sensor_width = 36.0`, `sensor_fit = 'AUTO'` (or `'HORIZONTAL'` for predictable 16:9 / 2.39:1 cinema crops) ensures every focal length (`24mm`, `35mm`, `50mm`, `85mm`, `135mm`) behaves identically to photographers' intuition.

| Format | `sensor_width` (mm) | `sensor_height` (mm) | Crop Factor vs FF | Typical Use |
| :--- | :---: | :---: | :---: | :--- |
| **Full Frame 35mm (Default)** | `36.0` | `24.0` | `1.00×` | Universal photography / product / archviz / Blendy default |
| **ARRI Alexa Mini LF (Large Format)** | `36.70` | `25.54` | `0.98×` | Modern prestige cinema |
| **Super 35 (3-perf cinema)** | `24.89` | `14.00` | `1.45×` | Classic Hollywood cinema (35mm S35 ≈ 50mm FF FOV) |
| **Medium Format (Hasselblad / GFX)** | `43.8` | `32.9` | `0.82×` | Luxury studio product & architectural photography (shallower DOF at equivalent framing) |

### 2.3 Architectural Vertical Correction (Tilt-Shift via `shift_y`)

Tilting a wide-angle camera upward to capture a tall building or product pedestal introduces **3-point perspective convergence** (vertical walls lean inward, making architecture feel amateur or unstable). Architectural photographers use a **Tilt-Shift (Perspective Control) lens** to keep the sensor plane strictly vertical (zero camera pitch) while shifting the lens upward.

In Blender (`bpy`), this is exact and effortless:
1. Keep the camera strictly level: set world pitch to `0°` (i.e., `forward.z = 0`, Blender `rotation_euler.x = pi/2`, `rotation_euler.y = 0`).
2. Compute the vertical height difference $\Delta z = z_{\text{target}} - z_{\text{cam}}$ at horizontal distance $d$ from the subject plane.
3. Because Blender's `shift_y` is normalized to the **fitted** frame dimension (verified in §1.2):
   $$\text{horizontal\_fit} = (\text{sensor\_fit} = \text{HORIZONTAL}) \lor (\text{sensor\_fit} = \text{AUTO} \land \text{aspect} \ge 1)$$
   $$\text{shift\_y} = \begin{cases} \dfrac{\Delta z}{2 \cdot d \cdot \tan(\theta_x / 2)} = \dfrac{\Delta z \cdot f_{\text{mm}}}{d \cdot W_{\text{sensor}}} & \text{if horizontal\_fit} \\[10pt] \dfrac{\Delta z}{2 \cdot d \cdot \tan(\theta_y / 2)} & \text{otherwise} \end{cases}$$
4. **Empirical verification (Blender 5.3.1):** For a `20 m` tall building (`x ∈ [-4, 4], z ∈ [0, 20]`), camera at `(0, -20, 1.6)` with `lens=24mm`, `sensor_width=36mm`, `1920×1080`: setting `shift_y = (10.0 - 1.6) * 24 / (20 * 36) = +0.28` placed `z = 10.0` at exact `ndc.y = 0.50000` with **`|x_top - x_bottom| = 0.00e+00`** (strictly parallel vertical lines!).
   - *Practical ceiling:* Real tilt-shift lenses top out around `|shift_y| <= 0.35`; beyond `0.45`, extreme top-of-frame stretching becomes visually unnatural—prefer pulling the camera back slightly or switching to a slightly wider lens.

### 2.4 Clipping Planes (`clip_start` / `clip_end`) & Depth Precision

Blender's default `clip_start = 0.1 m`, `clip_end = 1000.0 m` (`ratio = 10,000`) fails in two common AI-generated scenarios:
- **Too large `clip_start` on macro/product close-ups:** At `0.1 m` (`10 cm`), a close-up camera framing a watch or teacup slices right through the front geometry!
- **Too small `clip_start` + huge `clip_end` in EEVEE / raster Z-buffer:** Standard 24-bit/32-bit perspective depth buffers lose precision exponentially as `clip_end / clip_start` grows (`ratio > 10^5` triggers severe Z-fighting on coplanar architectural trim, decals, and overlapping glass in EEVEE and viewport). Cycles uses double/float ray intersections so it is far more tolerant, but still respects `clip_start` and `clip_end` as hard ray interval bounds (`[t_min, t_max]`).

**Dynamic Clipping Heuristic for `camera.py`:**
Given camera distance $d$ to the target and scene/target bounding radius $R_{\text{scene}}$ (and frontmost target distance $d_{\text{front}} = \max(0.005, d - R_{\text{target}})$):
```python
clip_start = max(0.001, min(0.1, d_front * 0.1))
clip_end = max(100.0, (d + R_scene) * 4.0)
# Guard Z-buffer ratio <= 50,000 for EEVEE safety when possible:
if clip_end / clip_start > 50000.0:
    clip_start = max(clip_start, clip_end / 50000.0)
```
Recommended manual presets:
- **Macro / Jewelry / Tabletop (<0.5 m):** `clip_start = 0.002–0.01`, `clip_end = 50.0`
- **Product / Character / Room (0.5–15 m):** `clip_start = 0.02–0.05`, `clip_end = 500.0`
- **Architecture / Landscape (>15 m):** `clip_start = 0.1–0.25`, `clip_end = 2500.0`

---

## 3. Physically Grounded Depth of Field (DOF)

### 3.1 Blender 5.3.1 `CameraDOFSettings` RNA Reference

| Property | Type | Default | Range (Soft) | Notes |
| :--- | :--- | :---: | :---: | :--- |
| `dof.use_dof` | `bool` | `False` | — | Must be `True` to enable DOF in Cycles & EEVEE. |
| `dof.focus_object` | `Object` | `None` | — | If set, tracks object origin projected along camera `-Z` axis and **ignores `focus_distance`**. |
| `dof.focus_subtarget` | `str` | `""` | — | Bone name when `focus_object` is an Armature. |
| `dof.focus_distance` | `float` | `10.0` | `0.0–5000.0` | Meters from camera optical center to focal plane. Active only when `focus_object is None`. |
| `dof.aperture_fstop` | `float` | `2.8` | `0.1–128.0` | Lower = shallower DOF / larger bokeh. **Default `2.8` is often too shallow for macro/close-ups!** |
| `dof.aperture_blades` | `int` | `0` | `0–16` | `0` = circular; `5–9` = realistic cinema iris polygons (`7` or `9` for studio lenses). Needs `>= 3`. |
| `dof.aperture_rotation` | `float` | `0.0` | `-π..π` | Rotation of polygon bokeh in radians. |
| `dof.aperture_ratio` | `float` | `1.0` | `0.01–2.0` | `1.0` = spherical bokeh; `1.33`–`2.0` = vertical oval anamorphic cinema bokeh (verified in Cycles 5.3.1). |

### 3.2 Thin-Lens Depth-of-Field Math (Preventing "Blurry Mush" & Toy-Scale Miniature Effect)

A classic AI Blender failure is blindly setting `aperture_fstop = 1.4` or `2.0` on a `30 cm` product shot or an `85mm` hero shot, which turns half the subject into illegible blur—or even worse, putting `f/1.4` on a `20 m` architectural scene, causing the **tilt-shift miniature illusion** (making a skyscraper look like a plastic model!).

Using the standard thin-lens optics model (with focal length $f$ in meters, focus distance $s$ in meters, f-number $N$, and full-frame Circle of Confusion limit $c \approx W_{\text{sensor}} / 1200 = 0.03\text{ mm} = 3\times 10^{-5}\text{ m}$):

- **Hyperfocal distance:**
  $$H = \frac{f^2}{N \cdot c} + f$$
- **Near and far sharp limits** (for $s < H$):
  $$D_{\text{near}} = \frac{s (H - f)}{H + s - 2f}, \qquad D_{\text{far}} = \frac{s (H - f)}{H - s}$$
- **Total sharp depth band:** $\Delta D = D_{\text{far}} - D_{\text{near}} \approx \dfrac{2 N c s^2}{f^2}$ (for $f \ll s \ll H$).
- **Solving for minimum safe f-stop $N_{\text{safe}}$** so a subject of camera-axis depth $\Delta z_{\text{subject}}$ stays acceptably sharp (from front surface to rear hero edge, or at least front 70% of depth):
  $$N_{\text{safe}} \ge \frac{\Delta z_{\text{subject}} \cdot f^2}{2 \cdot c \cdot s^2}$$

**Example calculation (why `f/2.8` ruins macro shots):**
- Product watch (`depth = 0.06 m`), `85mm` lens (`f = 0.085 m`), distance `s = 0.50 m`, `c = 0.00003 m`:
  - At `f/2.8`: $\Delta D \approx \frac{2 \times 2.8 \times 3\times 10^{-5} \times 0.25}{0.007225} = 0.0058\text{ m}$ (**only 5.8 mm sharp!** The watch case is completely blurry!).
  - Required $N_{\text{safe}}$ to keep the `0.06 m` watch sharp: $N \ge \frac{0.06 \times 0.007225}{2 \times 3\times 10^{-5} \times 0.25} \approx \mathbf{28.9}$ (or `f/11–f/16` if only the front dial + bezel needs tack sharpness!).
- Same `85mm` lens on a `2.0 m` chair at `s = 4.5 m`:
  - At `f/5.6`: $\Delta D \approx \frac{2 \times 5.6 \times 3\times 10^{-5} \times 20.25}{0.007225} = 0.94\text{ m}$ — front frame and cushion tack-sharp while background studio sweep melts smoothly!

### 3.3 Physically Grounded F-Stop Ranges by Shot Type

| Shot Category | Focal Length | Typical Distance | Recommended `aperture_fstop` | `aperture_blades` | `aperture_ratio` | Notes |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **Macro / Small Object Detail** | `85–135mm` | `0.15–0.6 m` | **`f/8.0 – f/16.0`** | `7` or `9` | `1.0` | Prevents miniature mush; use `f/5.6` only for intentional shallow accent focus on one bevel/logo. |
| **Tabletop / Product Hero** | `85–105mm` | `0.8–2.5 m` | **`f/5.6 – f/11.0`** | `9` | `1.0` | Entire product readable; seamless cyclorama softly separates. |
| **Character / Portrait / Medium** | `50–85mm` | `1.5–4.0 m` | **`f/2.8 – f/4.0`** | `9` | `1.0` (or `1.5` anamorphic) | Crisp eyes/hero plane, creamy environmental bokeh. |
| **Interior / Environmental Vignette** | `28–35mm` | `2.5–8.0 m` | **`f/4.0 – f/8.0`** | `7` | `1.0` (or `1.33` cinema) | Keeps architectural context legible without flat CGI harshness. |
| **Exterior Architecture / Landscape** | `24–35mm` | `10–60 m` | **`f/8.0 – f/11.0`** (or `use_dof=False`) | `7` | `1.0` | **Never** use `f/1.4–f/2.8` on architecture unless deliberately simulating a toy diorama! |
| **Audit Views (Diagnostic)** | `35–85mm` | Auto-framed | **`use_dof = False`** (or `f/11–f/16`) | `0` | `1.0` | Look-dev & geometry audit renders must be tack-sharp edge-to-edge so flaws aren't hidden by blur! |

---

## 4. Exact Mathematical Bounding-Box & Vertex Framing Solver

Naive framing formulas (`d = radius / sin(fov/2)`, or reading `cam.data.angle_x` / `angle_y`, or ignoring front-corner depth `-z_i`) systematically fail: they clip protruding corners on wide lenses, break in 16:9 or 9:16 aspect ratios, and waste 30–40% of frame space on rotated bounding boxes.

### 4.1 Step 1 — True Effective FOV (`tan_half_x`, `tan_half_y`)

Read directly from Blender's exact camera frustum (`cam.data.view_frame(scene=scene)`), which returns 4 frustum corner vectors in camera local space `[top_right, bottom_right, bottom_left, top_left]`:

```python
def get_effective_tan_half_fov(cam_data, scene) -> tuple[float, float]:
    """Return (tan(fov_x/2), tan(fov_y/2)) respecting sensor_fit & render aspect."""
    tr, br, bl, tl = cam_data.view_frame(scene=scene)
    z = abs(tr.z)  # view_frame corners lie at negative local Z
    tan_half_x = (tr.x - tl.x) / (2.0 * z)
    tan_half_y = (tr.y - br.y) / (2.0 * z)
    return tan_half_x, tan_half_y
```

Analytic equivalent (verified identical to `1e-7` across `AUTO`, `HORIZONTAL`, `VERTICAL` in `16:9`, `9:16`, and `1:1`):
$$\text{aspect} = \frac{\text{res}_x \cdot \text{pixel\_aspect}_x}{\text{res}_y \cdot \text{pixel\_aspect}_y}$$
- If `sensor_fit == 'HORIZONTAL'` or (`sensor_fit == 'AUTO'` and `aspect >= 1.0`):
  $$\tan(\theta_x/2) = \frac{W_{\text{sensor}}}{2 f}, \qquad \tan(\theta_y/2) = \frac{\tan(\theta_x/2)}{\text{aspect}}$$
- Else if `sensor_fit == 'VERTICAL'`:
  $$\tan(\theta_y/2) = \frac{H_{\text{sensor}}}{2 f}, \qquad \tan(\theta_x/2) = \tan(\theta_y/2) \cdot \text{aspect}$$
- Else (`sensor_fit == 'AUTO'` and `aspect < 1.0`, portrait):
  $$\tan(\theta_y/2) = \frac{W_{\text{sensor}}}{2 f}, \qquad \tan(\theta_x/2) = \tan(\theta_y/2) \cdot \text{aspect}$$

### 4.2 Step 2 — Collecting Target Points (Evaluated Vertices vs 8-Corner AABB)

- **Best accuracy (default for meshes):** Extract evaluated world-space mesh vertices via `depsgraph = bpy.context.evaluated_depsgraph_get()`, `obj_eval = obj.evaluated_get(depsgraph)`, `mesh = obj_eval.to_mesh()`, transformed by `obj_eval.matrix_world`. For very dense meshes (`> 8192` verts), stride-subsample uniformly via `numpy` (`verts[::step]`) — executes in `< 1 ms` and eliminates the 25–40% "empty phantom corner" padding caused by world AABBs on diagonal or L-shaped subjects!
- **Fallback (lights, curves without mesh, empties, or `use_bbox_only=True`):** Transform each target's 8 local `obj.bound_box` corners by `obj.matrix_world`.
- Always call `obj_eval.to_mesh_clear()` after extracting vertices to prevent memory leaks.

### 4.3 Step 3 — Camera Orthonormal Basis `(right, up, forward)`

Define spherical orbit angles from the subject center:
- `azimuth_deg = 0°` places the camera on the **`-Y` axis looking toward `+Y`** (Blender's standard "Front" view).
- `azimuth_deg = +35°` orbits counter-clockwise toward `+X` (front-right 3/4 hero angle).
- `elevation_deg = +20°` elevates the camera above the horizon looking down `20°`.

$$\mathbf{v}_{\text{to\_cam}} = \begin{pmatrix} \sin(\text{az}) \cos(\text{el}) \\ -\cos(\text{az}) \cos(\text{el}) \\ \sin(\text{el}) \end{pmatrix}, \qquad \mathbf{F} = -\mathbf{v}_{\text{to\_cam}}$$
$$\mathbf{R} = \text{normalize}(\mathbf{F} \times \mathbf{Z}_{\text{world}}), \qquad \mathbf{U} = \text{normalize}(\mathbf{R} \times \mathbf{F})$$
*(Pole guard: if $|\mathbf{F} \cdot \mathbf{Z}_{\text{world}}| > 0.9999$, substitute $\mathbf{Y}_{\text{world}}$ for $\mathbf{Z}_{\text{world}}$ so top-down `elevation_deg = 90°` never produces a NaN cross product!)*

Blender's camera local axes are `+X = right`, `+Y = up`, `-Z = forward` (`+Z = -forward`), so the camera world matrix at position $\mathbf{P}_{\text{cam}}$ is:
$$M_{\text{world}} = \begin{pmatrix} R_x & U_x & -F_x & P_{\text{cam},x} \\ R_y & U_y & -F_y & P_{\text{cam},y} \\ R_z & U_z & -F_z & P_{\text{cam},z} \\ 0 & 0 & 0 & 1 \end{pmatrix}$$

### 4.4 Step 4 — Exact Perspective Distance & Screen-Space Span Solver

Let $\mathbf{C}_{\text{target}} = \mathbf{C}_{\text{bbox}} + (0, 0, \text{look\_at\_z\_bias} \cdot H_{\text{bbox}})$ be the nominal look-at anchor. Project every target point $\mathbf{P}_i$ into the camera basis:
$$x_i = (\mathbf{P}_i - \mathbf{C}_{\text{target}}) \cdot \mathbf{R}, \qquad y_i = (\mathbf{P}_i - \mathbf{C}_{\text{target}}) \cdot \mathbf{U}, \qquad z_i = (\mathbf{P}_i - \mathbf{C}_{\text{target}}) \cdot \mathbf{F}$$
Note the sign of $z_i$: points **closer** to the camera than $\mathbf{C}_{\text{target}}$ have $z_i < 0$, so their depth in front of a camera at $\mathbf{P}_{\text{cam}} = \mathbf{C}_{\text{target}} - d \mathbf{F}$ is:
$$\text{depth}_i(d) = d + z_i > 0$$

1. **Closed-form symmetric lower bound** (fast initial bracket, accounts for front-corner depth $-z_i$!):
   $$d_{\text{closed}} = \max_i \left( \frac{|x_i|}{f_{\text{fill}} \cdot \tan(\theta_x/2)} - z_i,\; \frac{|y_i|}{f_{\text{fill}} \cdot \tan(\theta_y/2)} - z_i,\; -z_{\min} + \varepsilon \right)$$

2. **Exact projected-span refinement (bisection on strictly monotonic $d$):**
   For any $d > -z_{\min}$, the normalized half-frustum coordinates are:
   $$u_i(d) = \frac{x_i}{(d + z_i)\tan(\theta_x/2)}, \qquad v_i(d) = \frac{y_i}{(d + z_i)\tan(\theta_y/2)}$$
   The true rendered NDC spans (in $[0, 1]$) and projected bounding-box center offset are:
   $$\text{span}_x(d) = \frac{\max_i u_i - \min_i u_i}{2}, \qquad \text{span}_y(d) = \frac{\max_i v_i - \min_i v_i}{2}$$
   $$\text{mid}_u(d) = \frac{\max_i u_i + \min_i u_i}{2}, \qquad \text{mid}_v(d) = \frac{\max_i v_i + \min_i v_i}{2}$$
   Because $\max(\text{span}_x(d), \text{span}_y(d))$ is strictly monotonically decreasing for $d > -z_{\min}$, **32 iterations of bisection** solve $\max(\text{span}_x(d^*), \text{span}_y(d^*)) = f_{\text{fill}}$ to `< 1e-6` accuracy in `< 0.2 ms` (using vectorized `numpy`)!

3. **Orthographic camera variant (`cam.data.type == 'ORTHO'`):**
   No perspective foreshortening: $\text{span}_x = \max x_i - \min x_i$, $\text{span}_y = \max y_i - \min y_i$.
   Set `d = max(abs(min_z) + 1.0, (max_z - min_z) * 2.0)` and:
   - If `horizontal_fit`: `cam.data.ortho_scale = max(span_x, span_y * aspect) / fill_ratio`
   - Else: `cam.data.ortho_scale = max(span_y, span_x / aspect) / fill_ratio`

### 4.5 Step 5 — Rule-of-Thirds Screen-Space Offset & Clip-Guard

Let `rule_of_thirds_offset = (ox, oy)` specify the desired NDC displacement of the subject's projected center away from `(0.5, 0.5)` — e.g.:
- `(0.0, 0.0)` → dead center `(0.50, 0.50)`
- `(+1/6, 0.0)` → right vertical rule-of-thirds line `(0.667, 0.50)`
- `(-1/6, +1/12)` → left third, slightly above center `(0.333, 0.583)`

**Clip-Guard Safety Check:**
With a minimum frame edge margin `m = 0.04` (4% breathing room), the maximum safe offset without clipping is:
$$|o_x|_{\max} = \max(0.0,\; 0.5 - m - \tfrac{1}{2}\text{span}_x), \qquad |o_y|_{\max} = \max(0.0,\; 0.5 - m - \tfrac{1}{2}\text{span}_y)$$
- Default (`clip_guard="CLAMP_OFFSET"`): clamp `ox` to `[-|ox|_max, +|ox|_max]` and `oy` to `[-|oy|_max, +|oy|_max]`.
- Alternative (`clip_guard="PULL_BACK"`): shrink effective `fill_ratio` to `min(fill_ratio, 1.0 - 2*m - 2*max(|ox|, |oy|))` before solving `d`, guaranteeing exact rule-of-thirds placement with zero clipping!

**Applying the offset (`shift_x`/`shift_y` vs lateral target offset):**
The required NDC shift from the unshifted projected midpoint `(0.5 + mid_u/2, 0.5 + mid_v/2)` to `(0.5 + ox, 0.5 + oy)` is:
$$\Delta\text{ndc}_x = o_x - \frac{\text{mid}_u}{2}, \qquad \Delta\text{ndc}_y = o_y - \frac{\text{mid}_v}{2}$$
- **Via Optical Shift (recommended for stills & architectural framing — preserves exact camera perspective & parallel verticals!):**
  ```python
  if horizontal_fit:
      cam_data.shift_x = -delta_ndc_x
      cam_data.shift_y = -delta_ndc_y / aspect
  else:
      cam_data.shift_x = -delta_ndc_x * aspect
      cam_data.shift_y = -delta_ndc_y
  ```
- **Via Target Offset (recommended when camera will later orbit/dolly with `TRACK_TO`, where `shift_x=shift_y=0` is cleaner):**
  ```python
  cam_data.shift_x = 0.0
  cam_data.shift_y = 0.0
  cam_pos = target - forward * d_exact \
            - right * (delta_ndc_x * 2.0 * d_exact * tan_x) \
            - up    * (delta_ndc_y * 2.0 * d_exact * tan_y)
  ```

**Empirical Verification Results (Blender 5.3.1, verified against `world_to_camera_view`):**

| Test Geometry | Resolution / Lens | Target `fill_ratio` | Target Center NDC | Achieved Max Span | Achieved Center NDC | Clipped? |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Tall tower (`2×2×10 m`) | `1920×1080`, `24mm` | `0.7200` | `(0.5000, 0.5000)` | **`0.7200`** | `(0.5000, 0.5000)` | `False` |
| Wide car (`5×2×1.4 m`) + RoT | `1920×1080`, `85mm` | `0.7000` | `(0.5833, 0.4500)` | **`0.7000`** | `(0.5833, 0.4500)` | `False` |
| Wide car (`5×2×1.4 m`) Portrait | `1080×1920`, `50mm` | `0.7500` | `(0.5000, 0.5500)` | **`0.7500`** | `(0.5000, 0.5500)` | `False` |
| Asymmetric L-shape | `1920×1080`, `28mm` | `0.7200` | `(0.4000, 0.5000)` | **`0.7200`** | `(0.4000, 0.5000)` | `False` |

---

## 5. Smooth Camera Motion Rigs & Blender 5.x Slotted Actions

### 5.1 Constraint Architecture & Blender 5.3.1 Axis Conventions

| Constraint Type | Verified Blender 5.3.1 Defaults | Exact Camera Setup | Best Use Case |
| :--- | :--- | :--- | :--- |
| **`TRACK_TO`** | `track_axis='TRACK_NEGATIVE_Z'`, `up_axis='UP_Y'` | `c.target = aim_empty`; `c.track_axis = 'TRACK_NEGATIVE_Z'`; `c.up_axis = 'UP_Y'` | Orbit, dolly, crane, push-in. Keeps horizon strictly level (zero roll!). **Gimbal warning:** flips if camera crosses straight over the zenith (`elevation = ±90°`). |
| **`DAMPED_TRACK`** | `track_axis='TRACK_Y'` (**WRONG FOR CAMERA!**) | `c.target = aim_empty`; **`c.track_axis = 'TRACK_NEGATIVE_Z'`** | Overhead flyovers & steep crane arcs passing near zenith — uses shortest-arc swing with zero gimbal flip, at the cost of slight natural roll. |
| **`FOLLOW_PATH`** | `use_fixed_location=False`, `offset_factor=0.0`, `forward_axis='FORWARD_Y'`, `up_axis='UP_Z'` | `c.target = curve_obj`; **`c.use_fixed_location = True`**; keyframe `c.offset_factor` (`0.0 → 1.0`) | Smooth curved dolly / crane / spline flythroughs. Always pair with a `TRACK_TO` constraint stacked *after* `FOLLOW_PATH` so the camera glides along the curve while smoothly aiming at the hero! |

### 5.2 Core Cinematic Rig Patterns

1. **Pivot-Empty Orbit (Turntable & Partial Hero Sweep)**
   - Create an `EMPTY` (`CamOrbitPivot`) at the target center `C`.
   - Position camera at local offset `(0, -R*cos(el), R*sin(el))` relative to pivot, parent camera to pivot (`cam.parent = pivot`), and add `TRACK_TO` aiming at a separate `CamAimTarget` empty (or orient camera once facing pivot origin).
   - Animate `pivot.rotation_euler.z` from `start_az` to `start_az + sweep_rad`!
   - **Why Pivot-Empty beats keyframing camera XYZ directly:** Keyframing `(x, y)` on Bezier curves produces a polygonal chord instead of a constant-radius circle, causing the subject to grow and shrink mid-orbit. Rotating a single Z-axis on `CamOrbitPivot` produces a **mathematically exact circular arc** with pure 1-channel easing control (`LINEAR` for seamless 360° loops — set `frame_end + 1` or sweep `360° * (N-1)/N` so frame 1 and frame N don't duplicate! — or `BEZIER` `EASE_IN_OUT` for dramatic 45°–120° hero reveals).

2. **Dolly, Push-In & Vertigo (Dolly-Zoom) Rig**
   - Animate `cam.location` from `start_pos` to `end_pos` with `TRACK_TO` pointing at `CamAimTarget`.
   - **Vertigo / Hitchcock Dolly-Zoom exact formula:** To keep the subject at constant screen size while background perspective expands/compresses, keep the frustum width at distance $d(t)$ constant:
     $$d(t) \cdot \tan\left(\frac{\theta_x(t)}{2}\right) = \text{const} \implies f_{\text{mm}}(t) = f_0 \cdot \frac{d(t)}{d_0}$$
     Because $f_{\text{mm}}(t)$ is strictly linear in $d(t)$, keyframing linear `lens` alongside linear `location` (or matching eased Bezier curves on both `cam_obj.location` and `cam_data.lens` with identical handle ratios!) maintains **exact constant subject framing** across the entire shot!
   - **Rack Focus Animation:** Clear `cam.data.dof.focus_object = None`, enable `cam.data.dof.use_dof = True`, and keyframe `cam.data.dof.focus_distance` on the **Camera datablock** (`id_type='CAMERA'` slot) with smooth S-curve easing (`BEZIER`, `AUTO_CLAMPED`), OR parent/animate a `CamFocusTarget` empty from foreground object A to hero B (even cleaner when the camera is also moving!).

3. **Crane / Arc Spline Path Rig**
   - Build a 3D `NURBS` or `BEZIER` curve (`curve.dimensions = '3D'`, `spline.use_endpoint_u = True`).
   - Reset `cam.location = (0, 0, 0)` (important! `FOLLOW_PATH` adds `cam.location` as an offset!).
   - Add `FOLLOW_PATH` with `use_fixed_location = True` and keyframe `offset_factor` (`0.0 → 1.0`).
   - Stack `TRACK_TO` (`target = aim_empty`, `track_axis='TRACK_NEGATIVE_Z'`, `up_axis='UP_Y'`) directly below `FOLLOW_PATH`.

### 5.3 Blender 5.3.1 Slotted Actions & Handheld Camera Noise

In Blender 5.0+, `action.fcurves` no longer exists. Camera motion rigs must handle **two slots** (Object transforms + Camera optical data) cleanly through `_compat.py` (using `bpy_extras.anim_utils` on 5.x, falling back to `action.fcurves` on 4.x):

```python
from bpy_extras import anim_utils

def get_or_create_fcurve(id_block, data_path: str, index: int = 0, action=None):
    """Blender 5.x Slotted Action + Blender 4.x compatible F-Curve getter."""
    if id_block.animation_data is None:
        id_block.animation_data_create()
    ad = id_block.animation_data
    if action is None:
        action = ad.action or bpy.data.actions.new(f"{id_block.name}Action")
    ad.action = action

    if hasattr(action, "layers"):  # Blender 5.x Slotted Actions
        slot = ad.action_slot
        if slot is None:
            id_type = id_block.id_type  # 'OBJECT' or 'CAMERA'
            slot = action.slots.new(id_type=id_type, name=id_block.name)
            ad.action_slot = slot
        cb = anim_utils.action_ensure_channelbag_for_slot(action, slot)
        fcurves = cb.fcurves
    else:  # Blender 4.2–4.5 fallback
        fcurves = action.fcurves

    fc = fcurves.find(data_path, index=index)
    if fc is None:
        fc = fcurves.new(data_path=data_path, index=index)
    return fc
```

**Subtle Handheld Breathing / Documentary Noise (`FModifierNoise`):**
Never apply raw high-frequency jitter to camera position (looks like a broken tripod). Real handheld camera feel is **slow rotational breathing** (0.2°–0.6° pitch/yaw/roll drift) plus tiny positional sway (5–15 mm):

```python
def add_handheld_noise(
    cam_obj,
    rot_strength_deg: float = 0.35,
    loc_strength_m: float = 0.008,
    scale_frames: float = 28.0,
    seed_offset: float = 0.0,
    frame_range: tuple[int, int] | None = None,
    blend_frames: float = 12.0,
):
    """Add subtle organic handheld drift via F-Curve NOISE modifiers (Blender 5.x & 4.x)."""
    rot_rad = math.radians(rot_strength_deg)
    # Distinct irrational phase offsets prevent X/Y/Z diagonal correlation!
    channels = [
        ("rotation_euler", 0, rot_rad,        scale_frames,       1.7 + seed_offset),
        ("rotation_euler", 1, rot_rad * 0.45, scale_frames * 1.3, 13.3 + seed_offset), # less roll!
        ("rotation_euler", 2, rot_rad * 0.85, scale_frames * 1.1, 29.1 + seed_offset),
        ("location",       0, loc_strength_m, scale_frames * 1.4, 41.9 + seed_offset),
        ("location",       1, loc_strength_m * 0.5, scale_frames * 1.6, 53.7 + seed_offset),
        ("location",       2, loc_strength_m * 0.8, scale_frames * 1.2, 71.3 + seed_offset),
    ]
    for data_path, idx, strength, scale, phase in channels:
        if strength <= 0.0:
            continue
        fc = get_or_create_fcurve(cam_obj, data_path, index=idx)
        # Ensure at least one keyframe exists so ADD has a baseline!
        if len(fc.keyframe_points) == 0:
            base_val = getattr(cam_obj, data_path)[idx]
            fc.keyframe_points.insert(1, base_val)
            fc.update()
        mod = fc.modifiers.new(type='NOISE')
        mod.blend_type = 'ADD'      # CRITICAL: default is 'REPLACE'!
        mod.scale = scale           # Wavelength in frames (~24–40 for breathing drift)
        mod.strength = strength
        mod.phase = phase
        mod.depth = 2               # Subtle secondary micro-tremor octave
        mod.roughness = 0.35
        if frame_range is not None:
            mod.use_restricted_range = True
            mod.frame_start = float(frame_range[0])
            mod.frame_end = float(frame_range[1])
            mod.blend_in = blend_frames
            mod.blend_out = blend_frames
```

*Cinematic Motion Blur Reminder:* For animated camera moves, enable `scene.render.use_motion_blur = True` with the cinema **180° shutter rule**: `scene.render.motion_blur_shutter = 0.5` and `scene.render.motion_blur_position = 'CENTER'` (all verified in Blender 5.3.1).

---

## 6. Multi-Angle Look-Dev Audit Contact Sheet Design

Every Blendy hero asset/scene passes through a mandatory **4-View Visual Audit Contact Sheet** (`render_audit_views`), designed so any multimodal agent or human art director immediately spots geometry defects, UV stretching, plastic roughness collapse, floating ground contact, and poor silhouettes in one image.

### 6.1 The 4 Mandatory Audit Angles

| Tile | Position | Label | Lens (FF) | Azimuth / Elevation | Framing & Focus Strategy | What Visual Defects It Catches |
| :---: | :---: | :--- | :---: | :---: | :--- | :--- |
| **1** | Top-Left | `1. HERO (50mm)` | `50mm` (or active scene hero cam if already framed) | `az = +35°`, `el = +18°` | `fill_ratio = 0.72`, `use_dof = False` (or scene hero DOF) | Overall silhouette, proportion, composition balance, primary lighting & exposure. |
| **2** | Top-Right | `2. DETAIL CLOSE-UP (85mm)` | `85mm` | `az = +22°`, `el = +12°` | Tight crop centered on hero upper-mid/detail zone (`fill_ratio = 1.45` on full bbox, or `0.80` on inner 45% core bbox), `clip_start = 0.005`, `use_dof = False` | Hard un-beveled razor edges, faceted low-poly shading, UV stretch/seams, flat procedural roughness, bump artifacts. |
| **3** | Bottom-Left | `3. GRAZING SPECULAR (65mm)` | `65mm` | `az = -55°` (or opposite key light side), `el = +6°` | Low grazing angle (`el = 4°–8°`), `fill_ratio = 0.78`, `use_dof = False` | **Floor contact & floating gaps**, Fresnel specular response, roughness dynamic range, clearcoat/brushed anisotropy, contact shadows, normal-map inversion. |
| **4** | Bottom-Right | `4. OVERVIEW (35mm)` | `35mm` | `az = +135°` (rear-opposite 3/4), `el = +42°` | Wide elevated overview (`fill_ratio = 0.68`, includes ground plinth/context), `use_dof = False` | Back-side modeling holes, flipped backfaces, layout/spacing issues, clipping props, unmodeled rear geometry, shadow placement. |

*Note on Camera & Scene Hygiene:* `render_audit_views` MUST snapshot and restore the original `scene.camera`, `resolution_x/y`, `resolution_percentage`, `filepath`, `cycles.samples`, and delete all temporary audit cameras when finished so the user's `.blend` stays spotless.

### 6.2 Headless 2×2 Contact Sheet Compositing (Zero-Dependency `numpy` + `bpy.data.images`)

Because Blender 5.3.1 bundles `numpy 2.3.4` and `bpy.data.images`—but does **NOT** bundle `PIL`, cannot use `gpu.GPUOffScreen` in `--background`, and its bundled `OpenImageIO 3.1.16` lacks FreeType for `render_text`—the cleanest, fastest, 100% Blender 4.x/5.x headless pipeline is:

1. **Render 4 tiles** to temp PNG files `(tile_w, tile_h)` (default `(960, 540)` → stitched sheet is `1944 × 1104` with `8 px` dark charcoal gutters `#16161A` and `28 px` top label bars per tile, or clean `1920 × 1080` with overlaid semi-transparent dark pills in the top-left corner of each tile!).
   - *Design recommendation:* **Overlay semi-transparent dark header pill (`rgba(15, 15, 20, 0.78)`) + crisp `2×` scaled bitmap font** in the top-left corner of each tile, with a `4 px` `#1E1E24` gutter between quadrants! That keeps the exact output resolution predictable (`2*W + 4`, `2*H + 4`) and maximizes visual pixel area.
2. **Load each tile via `bpy.data.images.load(path, check_existing=False)`** → read flat `float32` RGBA via `foreach_get` → reshape `(H, W, 4)` → flip vertically `[::-1]` to natural top-down image coordinates → remove temp image datablock (`bpy.data.images.remove(img)`).
3. **Draw crisp ASCII labels via an embedded 5×7 bitmap font** (~55 lines of pure Python bitmasks covering `A–Z`, `0–9`, space, `.`, `-`, `_`, `/`, `:`, `(`, `)`, `%`, `°`). Stamp pixels at integer scale (`scale = max(2, tile_h // 240)`) directly into the `numpy` float32 RGBA canvas with 1px dark drop-shadow or dark pill backdrop.
4. **Save the stitched contact sheet cleanly WITHOUT double-AgX:**
   ```python
   # Flip top-down canvas back to Blender's bottom-up image row order!
   out_img = bpy.data.images.new(
       name="Blendy_AuditSheet",
       width=sheet_w,
       height=sheet_h,
       alpha=True,
       float_buffer=False,
   )
   out_img.colorspace_settings.name = "sRGB"
   out_img.pixels.foreach_set(canvas[::-1].astype(np.float32).ravel())
   out_img.filepath_raw = str(output_path)
   out_img.file_format = "PNG"
   out_img.save()  # NEVER use save_render() — it double-applies AgX!
   bpy.data.images.remove(out_img)
   ```

---

## 7. Camera Presets & Implementation Spec for `camera.py`

### 7.1 Curated Cinematography Presets (`CAMERA_PRESETS`)

```python
CAMERA_PRESETS = {
    "PRODUCT_HERO": {
        "lens_mm": 85.0,
        "sensor_width": 36.0,
        "fstop": 8.0,
        "aperture_blades": 9,
        "aperture_ratio": 1.0,
        "azimuth_deg": 35.0,
        "elevation_deg": 18.0,
        "fill_ratio": 0.72,
        "clip_start": 0.02,
        "clip_end": 250.0,
        "use_dof": True,
    },
    "ARCHITECTURAL": {
        "lens_mm": 24.0,
        "sensor_width": 36.0,
        "fstop": 11.0,
        "aperture_blades": 7,
        "aperture_ratio": 1.0,
        "azimuth_deg": 30.0,
        "elevation_deg": 0.0,       # Strictly level; use tilt-shift shift_y!
        "fill_ratio": 0.78,
        "clip_start": 0.1,
        "clip_end": 2000.0,
        "use_dof": False,
        "vertical_correction": True,
    },
    "CINEMA_ESTABLISHING": {
        "lens_mm": 35.0,
        "sensor_width": 36.0,
        "fstop": 4.0,
        "aperture_blades": 9,
        "aperture_ratio": 1.5,      # Subtle anamorphic oval bokeh
        "azimuth_deg": 38.0,
        "elevation_deg": 14.0,
        "fill_ratio": 0.65,
        "clip_start": 0.05,
        "clip_end": 1000.0,
        "use_dof": True,
    },
    "PORTRAIT_HERO": {
        "lens_mm": 85.0,
        "sensor_width": 36.0,
        "fstop": 2.8,
        "aperture_blades": 9,
        "aperture_ratio": 1.0,
        "azimuth_deg": 25.0,
        "elevation_deg": 8.0,
        "fill_ratio": 0.74,
        "clip_start": 0.02,
        "clip_end": 250.0,
        "use_dof": True,
    },
    "MACRO_DETAIL": {
        "lens_mm": 105.0,
        "sensor_width": 36.0,
        "fstop": 11.0,              # Safe f-stop preventing miniature mush
        "aperture_blades": 9,
        "aperture_ratio": 1.0,
        "azimuth_deg": 22.0,
        "elevation_deg": 12.0,
        "fill_ratio": 0.80,
        "clip_start": 0.002,
        "clip_end": 50.0,
        "use_dof": True,
    },
    "STANDARD_50MM": {
        "lens_mm": 50.0,
        "sensor_width": 36.0,
        "fstop": 5.6,
        "aperture_blades": 7,
        "aperture_ratio": 1.0,
        "azimuth_deg": 35.0,
        "elevation_deg": 20.0,
        "fill_ratio": 0.72,
        "clip_start": 0.05,
        "clip_end": 500.0,
        "use_dof": True,
    },
}
```

### 7.2 Public API Specification (`skills/blender-production/tools/camera.py`)

Matches `SPEC.md` Tool 5 contracts with full headless JSON-serializable return metadata:

1. **`create_camera(name="HeroCamera", lens_mm=50.0, fstop=2.8, sensor_width=36.0, dof_target=None, clip_start=0.05, clip_end=500.0, *, use_dof=None, aperture_blades=7, aperture_ratio=1.0, sensor_fit="AUTO", preset=None, set_active=True) -> bpy.types.Object`**
   - Applies optional `preset` from `CAMERA_PRESETS` first, then explicit overrides.
   - Enables `use_dof` automatically when `dof_target is not None` or `use_dof is True` (leaves `False` if `fstop is None`).
   - If `dof_target` is a `bpy.types.Object`, sets `cam.data.dof.focus_object = dof_target`; if a float, sets `focus_object = None` and `focus_distance = float(dof_target)`.
   - Links to active scene collection and optionally sets `scene.camera = cam_obj`.

2. **`frame_subject(camera, targets, azimuth_deg=35.0, elevation_deg=20.0, fill_ratio=0.72, rule_of_thirds_offset=(0.0, 0.0), look_at_z_bias=0.0, *, vertical_correction=False, use_shift_for_offset=True, use_evaluated_verts=True, clip_guard="CLAMP_OFFSET", auto_clip_planes=True, auto_focus=True, scene=None) -> dict`**
   - Accepts a single `Object`, `Collection`, or iterable of `Object`s (`targets`).
   - Extracts world-space evaluated mesh vertices (with uniform subsampling `<= 8192` verts per object) or 8-corner `bound_box` fallback.
   - If `vertical_correction=True`: forces `elevation_deg = 0.0`, computes level camera distance and architectural `shift_y` so vertical lines stay strictly parallel (`0.00` drift).
   - Otherwise solves exact projected span via vectorized bisection (§4.4), applies clip-guard + screen-space recentering (`shift_x`/`shift_y` or lateral offset), sets `camera.matrix_world`, updates `clip_start`/`clip_end` if `auto_clip_planes=True`, and updates `dof.focus_distance` (when `focus_object is None`) + returns a recommended `safe_fstop` based on subject depth!
   - Returns JSON-serializable verification dict: `distance`, `target_center`, `camera_location`, `shift_x`, `shift_y`, `ndc_bounds` (`min_x`, `max_x`, `min_y`, `max_y`), `achieved_fill_x`, `achieved_fill_y`, `clipped`, `recommended_min_fstop`.

3. **`animate_camera_orbit(camera, target, frame_start=1, frame_end=120, start_azimuth_deg=0.0, sweep_deg=360.0, elevation_deg=20.0, radius=None, easing="EASE_IN_OUT", *, fill_ratio=0.72, handheld_strength=0.0, seamless_loop=None) -> dict`**
   - If `radius is None`, invokes `frame_subject` math across `8` sample azimuths around the sweep and takes the **maximum required distance** so an elongated subject never clips when turning broadside!
   - Builds a `CamOrbitPivot` empty at target center, parents `camera` to pivot, sets `TRACK_TO` (`TRACK_NEGATIVE_Z`, `UP_Y`) onto `CamAimTarget`, and keyframes `pivot.rotation_euler.z` via `_compat.insert_keyframe_with_easing` (Blender 5.x Slotted Action + 4.x fallback).
   - If `seamless_loop` (or `abs(sweep_deg) == 360.0 and easing == "LINEAR"`), adjusts end angle by `(N-1)/N` or uses `frame_end + 1` so looping playback has zero duplicate-frame hitch.
   - Optionally layers `add_handheld_noise` (`blend_type='ADD'`).
   - Returns JSON-serializable rig summary (pivot name, aim name, radius, frame range, action/slot names).

4. **`animate_camera_dolly(camera, start_pos, end_pos, target, frame_start=1, frame_end=90, start_lens_mm=None, end_lens_mm=None, rack_focus_distances=None, *, easing="EASE_IN_OUT", vertigo_zoom=False, handheld_strength=0.0, enable_motion_blur=True) -> dict`**
   - Places `CamAimTarget` at `target` (world vector or `Object`), attaches `TRACK_TO` (`TRACK_NEGATIVE_Z`, `UP_Y`).
   - Keyframes `camera.location` on the `OBJECT` slot of the camera's slotted action.
   - If `vertigo_zoom=True` and `start_lens_mm` is given: auto-computes `end_lens_mm = start_lens_mm * (dist_end / dist_start)` for exact Hitchcock dolly-zoom!
   - Keyframes `camera.data.lens` and/or `camera.data.dof.focus_distance` on the `CAMERA` slot of the **same** Action (clearing `focus_object = None` whenever `rack_focus_distances` is passed!).
   - Optionally enables `use_motion_blur = True`, `motion_blur_shutter = 0.5`.
   - Returns JSON-serializable summary dict.

5. **`render_audit_views(scene, targets, output_dir, resolution=(960, 540), samples=32, *, keep_individual_views=True, contact_sheet_name="audit_contact_sheet.png", use_existing_hero_camera=False) -> dict`**
   - Saves & restores complete scene render/camera state in a `try ... finally` block.
   - Renders the 4 mandatory views (**Hero**, **Detail Close-Up**, **Grazing Specular**, **Elevated Overview**) using `frame_subject` with `use_dof = False` and crisp dynamic `clip_start`/`clip_end`.
   - Stitches the 4 PNGs into a labeled 2×2 contact sheet using pure `numpy` + embedded 5×7 bitmap font + `bpy.data.images.save()` (zero `PIL`, zero double-AgX!).
   - Returns JSON-serializable report dict with `contact_sheet_path`, per-view paths, framing metrics (`ndc_bounds`, `clipped`, `distance`), and render time.

---

## 8. Quick Reference Checklist for Coding Agents

- [ ] Always derive FOV via `cam.data.view_frame(scene=scene)` — **never** trust `angle_x`/`angle_y` for framing.
- [ ] Always scale `shift_y` by `1/aspect` in horizontal fit (and `shift_x` by `aspect` in vertical/portrait fit).
- [ ] Always evaluate meshes (`evaluated_get(depsgraph)`) for framing when possible so diagonal/rotated assets don't get shrunk by empty AABB corners.
- [ ] Always calibrate `aperture_fstop` to subject scale & distance (`f/8–f/16` for macro/product detail, `f/8–f/11` or off for architecture, `use_dof=False` for audit sheets).
- [ ] Always clear `cam.data.dof.focus_object = None` before numeric `focus_distance` rack-focus animation.
- [ ] Always set `DAMPED_TRACK.track_axis = 'TRACK_NEGATIVE_Z'` and `FModifierNoise.blend_type = 'ADD'`.
- [ ] Always animate `cam_obj` on an `OBJECT` slot and `cam_obj.data` (`lens`, `dof.focus_distance`) on a `CAMERA` slot in Blender 5.x Slotted Actions.
- [ ] Always save composited sRGB contact sheets via `img.save()` (with `canvas[::-1]` flip), **never** `img.save_render()`.
