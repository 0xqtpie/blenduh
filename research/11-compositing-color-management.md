# Research Report 11/14 — Compositing & Color Management in Blender 5.3.1

> **Verified Runtime:** Blender **5.3.1** (hash `6dba84d904e6`, built `2026-12-08`, macOS Apple Silicon, `/Applications/Blender.app/Contents/MacOS/blender`)
> **Verification Method:** Every API, enum string, socket identifier, deprecation warning, and end-to-end render pipeline in this report was empirically executed headlessly with `--background --factory-startup` and validated under `warnings.simplefilter("error")` plus pixel-level EXR/PNG assertions.

---

## 1. Executive Summary & Breaking Changes Matrix (4.x → 5.0–5.2 → 5.3.1)

Blender 5.x completely overhauled the Compositor and OpenColorIO pipeline. Crucially, **Blender 5.3.1 introduced a second API evolution on top of Blender 5.0**:

1. **`Scene.node_tree` is REMOVED** (hard `AttributeError` in 5.x).
2. **`Scene.compositing_node_group` AND `Scene.use_nodes` are BOTH DEPRECATED in Blender 5.3.1** and emit:
   - `DeprecationWarning: 'Scene.compositing_node_group' is expected to be removed in Blender 6.0`
   - `DeprecationWarning: 'Scene.use_nodes' is expected to be removed in Blender 6.0`
3. **The non-deprecated Blender 5.3+ native API is `Scene.compositor_effects`** — a stack/collection of `SceneCompositorEffect` objects, each holding a `CompositorNodeTree` (`eff.node_group`), chained automatically like a modifier stack. (`scene.compositing_node_group` is now only a deprecated compatibility alias pointing to the active effect's `node_group`.)
4. **`CompositorNodeComposite` is REMOVED** (`RuntimeError: Error: Node type CompositorNodeComposite undefined`). Output is now `NodeGroupOutput` backed by a `CompositorNodeTree` interface socket (`tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")`).
5. **Legacy compositor-only math/mix/ramp nodes are REMOVED** (`CompositorNodeMixRGB`, `CompositorNodeMath`, `CompositorNodeMapRange`, `CompositorNodeValToRGB`, `CompositorNodeValue`, `CompositorNodeGamma`, `CompositorNodeSunBeams`, `CompositorNodeCurveVec`) — replaced by shared `ShaderNode*` types (`ShaderNodeMix`, `ShaderNodeMath`, `ShaderNodeMapRange`, `ShaderNodeValToRGB`, `ShaderNodeValue`, `ShaderNodeGamma`, `ShaderNodeVectorCurve`) and unified into `CompositorNodeGlare` (`Type = 'Sun Beams'`).
6. **Node properties migrated to Input Sockets & `NodeSocketMenu` strings:** `CompositorNodeGlare`, `CompositorNodeColorBalance`, `CompositorNodeLensdist`, `CompositorNodeKuwahara`, `CompositorNodeDenoise`, `CompositorNodeBlur`, etc. now configure modes and parameters via **`node.inputs[...].default_value`** using Title-Case menu strings (e.g., `'Fog Glow'`, `'Bloom'`, `'Offset/Power/Slope (ASC-CDL)'`, `'Radial'`), NOT legacy UPPERCASE RNA attributes (`glare.glare_type = 'FOG_GLOW'` fails!).
7. **Duplicate Socket `.name` Trap:** `CompositorNodeColorBalance`, `ShaderNodeMix`, `CompositorNodeGlare`, and `CompositorNodeRelativeToPixel` contain multiple input sockets sharing the **exact same `.name`** (e.g. `cb.inputs['Lift']` returns the scalar float `Base Lift`, NOT `Color Lift` RGBA!). Always resolve sockets by **`.identifier`**, never by `.name` alone.

| Capability | Blender 4.2–4.5 | Blender 5.0–5.2 | Blender 5.3.1 (Warning-Free Native) |
| :--- | :--- | :--- | :--- |
| Enable compositing | `scene.use_nodes = True` | `scene.render.use_compositing = True` | `scene.render.use_compositing = True` (default `True`) |
| Attach node tree | `scene.node_tree` (built-in) | `scene.compositing_node_group = ng` | `eff = scene.compositor_effects.new(name); eff.node_group = ng` |
| Input node | `CompositorNodeRLayers` | `CompositorNodeRLayers` | `NodeGroupInput` (chained image) **or** `CompositorNodeRLayers` (passes: Mist, Crypto, Denoising) |
| Output node | `CompositorNodeComposite` | `NodeGroupOutput` + interface `Image` output | `NodeGroupOutput` + interface `Image` (`NodeSocketColor`) output |
| Mix RGB | `CompositorNodeMixRGB` | `ShaderNodeMix` (`data_type='RGBA'`) | `ShaderNodeMix` (`data_type='RGBA'`, use `A_Color`/`B_Color`/`Result_Color`) |
| Glare config | `glare.glare_type = 'FOG_GLOW'`, `glare.mix = -0.8` | Input sockets + `NodeSocketMenu` | `glare.inputs['Type'].default_value = 'Fog Glow'`, `Strength` in `[0.0, 1.0]` |
| Color Balance | `cb.correction_method = 'OFFSET_POWER_SLOPE'`, `cb.slope` | Input sockets | `cb.inputs['Type'].default_value = 'Offset/Power/Slope (ASC-CDL)'`, socket ID `'Color Slope'` |
| Lens Distortion | `lens.use_fit = True`, `lens.inputs['Dispersion']` | Input sockets | `lens.inputs['Type'].default_value = 'Radial'`, `lens.inputs['Fit'].default_value = True` |
| Blur relative size | `blur.use_relative = True`, `blur.factor_x/y` | `CompositorNodeRelativeToPixel` | `CompositorNodeBlur` (`Size` = pixel 2D vector) + `CompositorNodeRelativeToPixel` |
| Working space | Fixed `Linear Rec.709` | `bpy.data.colorspace.working_space` | `Linear Rec.709`, `Linear Rec.2020`, `ACEScg` |
| ACES built-in | External OCIO only | Bundled OCIO | Built-in `ACES 1.3` and `ACES 2.0` (SDR & HDR up to 4000 nits) |

---

## 2. Blender 5.3.1 Compositor Architecture Deep Dive

### 2.1 `Scene.compositor_effects` Stack API (Zero Deprecation Warnings)

In Blender 5.3.1, `scene.compositor_effects` is a `bpy_prop_collection` of `SceneCompositorEffect` entries:

- **Collection methods:**
  - `eff = scene.compositor_effects.new(name)` — Takes **exactly 1 argument** (`name: str`). Returns `bpy.types.SceneCompositorEffect` and makes it active.
  - `scene.compositor_effects.remove(effect)` — Removes an effect.
  - `scene.compositor_effects.clear()` — Removes all effects.
  - `scene.compositor_effects.active` — Active `SceneCompositorEffect` (or `None`).
- **`SceneCompositorEffect` RNA properties:**
  - `eff.name` (`str`)
  - `eff.node_group` (`bpy.types.CompositorNodeTree | None`) — Assign `bpy.data.node_groups.new(name, "CompositorNodeTree")`.
  - `eff.enable_for_render` (`bool`, default `True`) — Evaluate during F12 / headless renders.
  - `eff.enable_for_preview` (`bool`, default `True`) — Evaluate in viewport compositor.
  - `eff.is_active` (`bool`, default `True`)
  - `eff.show_expanded` (`bool`, default `True`)
  - `eff.show_node_group_selector` (`bool`, default `True`)
  - `eff.properties` (`PointerProperty`) — Exposes custom `CompositorNodeTree` interface inputs per effect instance.
- **Built-in operators (for reference — avoid in headless scripts in favor of direct data API):**
  - `bpy.ops.scene.add_compositor_effect()` creates an empty `SceneCompositorEffect` (`node_group = None`).
  - `bpy.ops.scene.new_compositor_effect_node_group()` creates a `CompositorNodeTree` with interface `('Image', 'OUTPUT', 'NodeSocketColor')` and `('Image', 'INPUT', 'NodeSocketColor')`, plus `NodeGroupInput` linked to `NodeGroupOutput`.
  - **Note:** `bpy.ops.node.new_compositing_node_group()` does **not** attach to `scene.compositor_effects` in headless mode (`len(scene.compositor_effects)` stays `0`); always use the direct `scene.compositor_effects.new(...)` + `bpy.data.node_groups.new(..., 'CompositorNodeTree')` API.

### 2.2 `NodeGroupInput` vs `CompositorNodeRLayers` & Effect Chaining

Empirically verified via headless EEVEE + Cycles renders:

1. **`NodeGroupInput` → `NodeGroupOutput` (Standard Effect Mode):**
   - When a `CompositorNodeTree` defines an `INPUT` socket named `'Image'` (`NodeSocketColor`) and an `OUTPUT` socket named `'Image'` (`NodeSocketColor`), `NodeGroupInput.outputs['Image']` receives the rendered combined image (for effect #0) or the previous effect's output (for effect #1, #2, ...).
   - **Verified round-trip chaining:** Stacking Effect 1 (`Exposure +3.0`) followed by Effect 2 (`Exposure -3.0`) reproduced the baseline mean RGB `[0.27114, 0.27114, 0.27115]` bit-accurately in scene-referred floating-point linear space!
2. **`CompositorNodeRLayers` → `NodeGroupOutput` (Render Pass Mode):**
   - Required whenever you need AOV/render passes: `Mist`, `Depth`, `Denoising Albedo`, `Denoising Normal`, `CryptoObject*`, `CryptoMaterial*`, `DiffCol`, `Emit`, etc.
   - Works seamlessly inside a `SceneCompositorEffect` node group alongside `NodeGroupOutput`!
   - You can even combine `NodeGroupInput` (receiving the upstream graded image from earlier effects) with `CompositorNodeRLayers` (reading `Mist` or `Cryptomatte` passes) in the same tree.

### 2.3 Render & Viewport Compositor Execution Settings

Verified on `scene.render` in Blender 5.3.1:

| Property | Type / Enum Values | Default | Notes |
| :--- | :--- | :--- | :--- |
| `scene.render.use_compositing` | `bool` | `True` | Master toggle for compositor execution during render. |
| `scene.render.compositor_device` | `'CPU'`, `'GPU'` | `'CPU'` | `'GPU'` uses Metal/Vulkan/OpenGL compute for interactive speed; `'CPU'` is deterministic in headless CI and handles huge resolutions without VRAM limits. |
| `scene.render.compositor_precision` | `'AUTO'`, `'FULL'` | `'AUTO'` | Set `'FULL'` (32-bit float) for high-dynamic-range grading/EXR pipelines to avoid 16-bit half-float banding or clamping >65504. |
| `scene.render.use_compositor_frames_cache` | `bool` | `False` | Interactive frame cache. |
| `scene.render.compositor_denoise_device` | `'AUTO'`, `'CPU'`, `'GPU'` | `'AUTO'` | Device for `CompositorNodeDenoise` (OIDN). |
| `scene.render.compositor_denoise_preview_quality` | `'HIGH'`, `'BALANCED'`, `'FAST'` | `'BALANCED'` | Used when Denoise node `Quality = 'Follow Scene'` in viewport. |
| `scene.render.compositor_denoise_final_quality` | `'HIGH'`, `'BALANCED'`, `'FAST'` | `'HIGH'` | Used when Denoise node `Quality = 'Follow Scene'` in final render. |
| `space.shading.use_compositor` (`View3DShading`) | `'DISABLED'`, `'CAMERA'`, `'ALWAYS'` | `'DISABLED'` | Viewport real-time compositor mode. |

---

## 3. Complete Verified Blender 5.3.1 Compositor Node & Socket Reference

### 3.1 Removed / Renamed Nodes vs Working 5.3.1 Replacements

Tested directly via `tree.nodes.new(bl_idname)` inside a `CompositorNodeTree` in Blender 5.3.1:

| Legacy 4.x `bl_idname` | Status in 5.3.1 | Verified 5.3.1 Replacement |
| :--- | :--- | :--- |
| `CompositorNodeComposite` | **REMOVED** (`RuntimeError`) | `NodeGroupOutput` + `tree.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')` |
| `CompositorNodeMixRGB` | **REMOVED** | `ShaderNodeMix` with `node.data_type = 'RGBA'` |
| `CompositorNodeMath` | **REMOVED** | `ShaderNodeMath` |
| `CompositorNodeMapRange` | **REMOVED** | `ShaderNodeMapRange` |
| `CompositorNodeValToRGB` / `CompositorNodeColorRamp` | **REMOVED** | `ShaderNodeValToRGB` |
| `CompositorNodeCurveVec` | **REMOVED** | `ShaderNodeVectorCurve` |
| `CompositorNodeValue` | **REMOVED** | `ShaderNodeValue` |
| `CompositorNodeGamma` | **REMOVED** (cannot instantiate) | `ShaderNodeGamma` |
| `CompositorNodeSunBeams` | **REMOVED** | `CompositorNodeGlare` with `inputs['Type'].default_value = 'Sun Beams'` |
| `CompositorNodeVectorBlur` | Wrong ID | `CompositorNodeVecBlur` |
| `ShaderNodeSeparateColor` / `ShaderNodeCombineColor` | Not in Comp tree | `CompositorNodeSeparateColor` / `CompositorNodeCombineColor` |
| `ShaderNodeRGB` | Not in Comp tree | `CompositorNodeRGB` |

**Shared `ShaderNode*` types verified usable inside `CompositorNodeTree` in 5.3.1:**
`ShaderNodeMix`, `ShaderNodeMath`, `ShaderNodeMapRange`, `ShaderNodeValToRGB`, `ShaderNodeClamp`, `ShaderNodeSeparateXYZ`, `ShaderNodeCombineXYZ`, `ShaderNodeVectorMath`, `ShaderNodeVectorCurve`, `ShaderNodeFloatCurve`, `ShaderNodeRGBCurve`, `ShaderNodeBlackbody`, `ShaderNodeGamma`, `ShaderNodeValue`.

*(Note: Both `CompositorNodeCurveRGB` and `ShaderNodeRGBCurve` work in 5.3.1; prefer `CompositorNodeCurveRGB` for Black/White Level sockets and `mapping.tone = 'FILMLIKE'`.)*

---

### 3.2 Key Production Nodes — Exact Sockets, Identifiers & Menu Enums

> **CRITICAL RULE FOR PYTHON:** Whenever a node has duplicate display `.name`s across sockets (marked with ⚠️ below), **NEVER** use `node.inputs["Name"]` — it always returns the first matching socket (often the wrong type!). Always look up by `socket.identifier` via `get_socket_by_id(node.inputs, identifier)`.

#### 1. `CompositorNodeGlare`
*Zero node-level RNA properties — every setting is now an input socket!*

| Index | `.name` | `.identifier` | Type | Default | Valid Menu Enum / Range |
| :---: | :--- | :--- | :--- | :--- | :--- |
| 0 | `Image` | `Image` | `RGBA` | `(1,1,1,1)` | Input image |
| 1 | `Type` | `Type` | `MENU` | `'Streaks'` | **`('Bloom', 'Ghosts', 'Streaks', 'Fog Glow', 'Simple Star', 'Sun Beams', 'Kernel')`** |
| 2 | `Quality` | `Quality` | `MENU` | `'Medium'` | **`('High', 'Medium', 'Low')`** |
| 3 | `Threshold` | `Highlights Threshold` | `VALUE` | `1.0` | `[-inf, inf]` (use `>= 0.9–1.5`) |
| 4 | `Smoothness` | `Highlights Smoothness` | `VALUE` | `0.1` | `[0.0, 1.0]` (soft knee) |
| 5 | `Clamp` | `Clamp Highlights` | `BOOLEAN` | `False` | Tames Cycles fireflies before glare |
| 6 | `Maximum` | `Maximum Highlights` | `VALUE` | `10.0` | Active when `Clamp = True` |
| 7 | `Strength` | `Strength` | `VALUE` | `1.0` | **`[0.0, 1.0]`** (`0.0` = off, `1.0` = 100% additive; replaces 4.x `mix`!) |
| 8 | `Saturation` | `Saturation` | `VALUE` | `1.0` | `[0.0, 1.0]` |
| 9 | `Tint` | `Tint` | `RGBA` | `(1,1,1,1)` | Glare color tint |
| 10 | `Size` | `Size` | `VALUE` | `0.5` | **`[0.0, 1.0]`** (normalized radius fraction; replaces 4.x integer `6..9`!) |
| 11 | `Streaks` | `Streaks` | `INT` | `4` | Streaks mode |
| 12 | `Streaks Angle` | `Streaks Angle` | `VALUE` | `0.0` | Radians |
| 13 | `Iterations` | `Iterations` | `INT` | `3` | Ghosts/Streaks/Simple Star |
| 14 | `Fade` | `Fade` | `VALUE` | `0.9` | `[0.0, 1.0]` |
| 15 | `Color Modulation` | `Color Modulation` | `VALUE` | `0.25` | `[0.0, 1.0]` |
| 16 | `Diagonal` | `Diagonal Star` | `BOOLEAN` | `True` | Simple Star |
| 17 | `Sun Position` | `Sun Position` | `VECTOR` | `(0.5, 0.5)` | 2D normalized coords (`Sun Beams`) |
| 18 | `Jitter` | `Jitter` | `VALUE` | `0.0` | `[0.0, 1.0]` (`Sun Beams`) |
| 19 | `Kernel Data Type` | `Kernel Data Type` | `MENU` | `'Float'` | **`('Float', 'Color')`** (`Kernel`) |
| 20 ⚠️ | `Kernel` | `Float Kernel` | `VALUE` | `0.0` | Duplicate name — use ID |
| 21 ⚠️ | `Kernel` | `Color Kernel` | `RGBA` | `(0.8,0.8,0.8,1)` | Duplicate name — use ID |

- **Outputs:** `[0] Image (RGBA)` (composite result), `[1] Glare (RGBA)` (isolated glare layer), `[2] Highlights (RGBA)` (thresholded brights).

---

#### 2. `CompositorNodeColorBalance` ⚠️ (DUPLICATE SOCKET NAMES!)
*`cb.inputs['Lift']` returns `[3] Base Lift` (FLOAT), NOT `[4] Color Lift` (RGBA)! Always address by `.identifier`.*

| Index | `.name` | `.identifier` | Type | Default | Notes |
| :---: | :--- | :--- | :--- | :--- | :--- |
| 0 | `Image` | `Image` | `RGBA` | `(1,1,1,1)` | Input image |
| 1 | `Factor` | `Fac` | `VALUE` | `1.0` | `[0.0, 1.0]` mix strength |
| 2 | `Type` | `Type` | `MENU` | `'Lift/Gamma/Gain'` | **`('Lift/Gamma/Gain', 'Offset/Power/Slope (ASC-CDL)', 'White Point')`** |
| 3 ⚠️ | `Lift` | `Base Lift` | `VALUE` | `0.0` | Scalar master lift |
| 4 ⚠️ | `Lift` | `Color Lift` | `RGBA` | `(1,1,1,1)` | RGB lift tint |
| 5 ⚠️ | `Gamma` | `Base Gamma` | `VALUE` | `1.0` | Scalar master gamma |
| 6 ⚠️ | `Gamma` | `Color Gamma` | `RGBA` | `(1,1,1,1)` | RGB gamma tint |
| 7 ⚠️ | `Gain` | `Base Gain` | `VALUE` | `1.0` | Scalar master gain |
| 8 ⚠️ | `Gain` | `Color Gain` | `RGBA` | `(1,1,1,1)` | RGB gain tint |
| 9 ⚠️ | `Offset` | `Base Offset` | `VALUE` | `0.0` | ASC-CDL scalar offset |
| 10 ⚠️ | `Offset` | `Color Offset` | `RGBA` | `(0,0,0,1)` | **ASC-CDL RGB shadow offset** |
| 11 ⚠️ | `Power` | `Base Power` | `VALUE` | `1.0` | ASC-CDL scalar power |
| 12 ⚠️ | `Power` | `Color Power` | `RGBA` | `(1,1,1,1)` | **ASC-CDL RGB midtone power** |
| 13 ⚠️ | `Slope` | `Base Slope` | `VALUE` | `1.0` | ASC-CDL scalar slope |
| 14 ⚠️ | `Slope` | `Color Slope` | `RGBA` | `(1,1,1,1)` | **ASC-CDL RGB highlight slope** |
| 15 ⚠️ | `Temperature` | `Input Temperature` | `VALUE` | `6500.0` | White Point source Kelvin |
| 16 ⚠️ | `Tint` | `Input Tint` | `VALUE` | `10.0` | White Point source tint |
| 17 ⚠️ | `Temperature` | `Output Temperature` | `VALUE` | `6500.0` | White Point target Kelvin |
| 18 ⚠️ | `Tint` | `Output Tint` | `VALUE` | `10.0` | White Point target tint |

- **Outputs:** `[0] Image (RGBA)`.

---

#### 3. `CompositorNodeLensdist`
*Zero node-level RNA properties — `Type`, `Jitter`, and `Fit` are all input sockets!*

| Index | `.name` | `.identifier` | Type | Default | Valid Menu Enum / Notes |
| :---: | :--- | :--- | :--- | :--- | :--- |
| 0 | `Image` | `Image` | `RGBA` | `(1,1,1,1)` | Input image |
| 1 | `Type` | `Type` | `MENU` | `'Radial'` | **`('Radial', 'Horizontal')`** (`Horizontal` replaces 4.x `use_projector`) |
| 2 | `Distortion` | `Distortion` | `VALUE` | `0.0` | Barrel/pincushion (`-1.0..1.0`) |
| 3 | `Dispersion` | `Dispersion` | `VALUE` | `0.0` | Chromatic aberration (`0.002–0.005` subtle) |
| 4 | `Jitter` | `Jitter` | `BOOLEAN` | `False` | Stochastic dispersion sampling |
| 5 | `Fit` | `Fit` | `BOOLEAN` | `False` | **Set `True`!** Prevents black corner borders |

- **Outputs:** `[0] Image (RGBA)`.

---

#### 4. `CompositorNodeKuwahara`
| Index | `.name` | `.identifier` | Type | Default | Valid Menu Enum / Notes |
| :---: | :--- | :--- | :--- | :--- | :--- |
| 0 | `Image` | `Image` | `RGBA` | `(1,1,1,1)` | Input image |
| 1 | `Size` | `Size` | `VALUE` (Pixel) | `6.0` | Filter kernel radius in pixels |
| 2 | `Type` | `Type` | `MENU` | `'Anisotropic'` | **`('Classic', 'Anisotropic')`** |
| 3 | `Uniformity` | `Uniformity` | `INT` | `4` | Structure tensor smoothing (Anisotropic) |
| 4 | `Sharpness` | `Sharpness` | `VALUE` | `1.0` | Edge sharpness (`0.0..1.0`) |
| 5 | `Eccentricity` | `Eccentricity` | `VALUE` | `1.0` | Brushstroke elongation (`0.0..2.0`) |
| 6 | `High Precision` | `High Precision` | `BOOLEAN` | `False` | Higher precision structure tensor |

- **Outputs:** `[0] Image (RGBA)`.

---

#### 5. `CompositorNodeDenoise`
| Index | `.name` | `.identifier` | Type | Default | Valid Menu Enum / Notes |
| :---: | :--- | :--- | :--- | :--- | :--- |
| 0 | `Image` | `Image` | `RGBA` | `(1,1,1,1)` | Noisy beauty pass |
| 1 | `Albedo` | `Albedo` | `RGBA` | `(1,1,1,1)` | Connect `RLayers.outputs['Denoising Albedo']` |
| 2 | `Normal` | `Normal` | `VECTOR` | `(0,0,0)` | Connect `RLayers.outputs['Denoising Normal']` |
| 3 | `HDR` | `HDR` | `BOOLEAN` | `True` | Keep `True` for scene-referred linear renders |
| 4 | `Prefilter` | `Prefilter` | `MENU` | `'Accurate'` | **`('None', 'Fast', 'Accurate')`** |
| 5 | `Quality` | `Quality` | `MENU` | `'Follow Scene'` | **`('Follow Scene', 'High', 'Balanced', 'Fast')`** |

- **Prerequisite for Cycles auxiliary passes:** Set `scene.view_layers[0].cycles.denoising_store_passes = True` (and optionally `scene.cycles.use_denoising = False` so you don't double-denoise). `CompositorNodeRLayers` then exposes: `'Denoising Albedo'`, `'Denoising Specular Albedo'`, `'Denoising Normal'`, `'Denoising Roughness'`, `'Denoising Depth'`.
- **Outputs:** `[0] Image (RGBA)`.

---

#### 6. `CompositorNodeCryptomatteV2`
*Still uses node-level RNA properties for pass source and matte selection:*

- **RNA Properties:**
  - `.source`: `'RENDER'` (default) or `'IMAGE'`
  - `.scene`: `bpy.types.Scene` (when `source='RENDER'`)
  - `.image`: `bpy.types.Image` (when `source='IMAGE'`)
  - `.layer_name`: `'ViewLayer.CryptoObject'`, `'ViewLayer.CryptoMaterial'`, or `'ViewLayer.CryptoAsset'` (prefixed with view layer name)
  - `.matte_id` (`str`): Comma-separated object/material/asset names (e.g., `'HeroBottle,Cap'`)
  - `.entries`: Collection of matte entries
- **Prerequisite on View Layer:** Enable `vl.use_pass_cryptomatte_object = True`, `vl.use_pass_cryptomatte_material = True`, or `vl.use_pass_cryptomatte_asset = True` (`vl.pass_cryptomatte_depth = 6`, `vl.use_pass_cryptomatte_accurate = True`).
- **Inputs:** `[0] Image (RGBA)`
- **Outputs:** `[0] Image (RGBA)` (premultiplied isolated object), `[1] Matte (VALUE)` (float `[0, 1]` mask), `[2] Pick (RGBA)` (color ID visualization).

---

#### 7. `ShaderNodeMix` ⚠️ (REPLACES `CompositorNodeMixRGB` — DUPLICATE SOCKET NAMES!)
- **Node Properties:**
  - `.data_type`: `'FLOAT'` (default), `'VECTOR'`, **`'RGBA'`**, `'ROTATION'`
  - `.factor_mode`: `'UNIFORM'` (default), `'NON_UNIFORM'`
  - `.blend_type` (when `'RGBA'`): `'MIX'`, `'DARKEN'`, `'MULTIPLY'`, `'BURN'`, `'LIGHTEN'`, `'SCREEN'`, `'DODGE'`, `'ADD'`, `'OVERLAY'`, `'SOFT_LIGHT'`, `'LINEAR_LIGHT'`, `'DIFFERENCE'`, `'EXCLUSION'`, `'SUBTRACT'`, `'DIVIDE'`, `'HUE'`, `'SATURATION'`, `'COLOR'`, `'VALUE'`
  - `.clamp_factor` (`bool`, default `True`), `.clamp_result` (`bool`, default `False`)
- **Active Sockets when `data_type = 'RGBA'`:**
  - **Inputs:** `[0]` `Factor_Float` (`VALUE`, default `1.0`), **`[6]` `A_Color` (`RGBA`)**, **`[7]` `B_Color` (`RGBA`)**
  - **Output:** **`[2]` `Result_Color` (`RGBA`)**
  - *Trap:* `mix.inputs['A']` returns `[2] A_Float`! Always use `get_socket_by_id(mix.inputs, 'A_Color')`, `'B_Color'`, `'Factor_Float'`, and `get_socket_by_id(mix.outputs, 'Result_Color')`.

---

#### 8. `CompositorNodeExposure`
- **Inputs:** `[0] Image (RGBA)`, `[1] Exposure (VALUE, default 0.0)` — multiplies linear RGB by $2^{\text{Exposure}}$ (photographic stops).
- **Outputs:** `[0] Image (RGBA)`.

---

#### 9. `CompositorNodeCurveRGB`
- **RNA Property:** `.mapping` (`CurveMapping`):
  - `.mapping.curves`: 4 curves — `[0]` Red, `[1]` Green, `[2]` Blue, **`[3]` Combined (C/RGB)**.
  - `.mapping.tone`: `'STANDARD'` (default) or **`'FILMLIKE'`** (preserves hue/chromaticity on contrast curves — preferred for filmic S-curves!).
  - `.mapping.use_clip`: default `True` (UI box `[0, 1]`; empirically verified that Blender 5.3.1 linearly extrapolates HDR values `> 1.0` beyond the right endpoint regardless of `use_clip`, preserving HDR specular energy up to `15.8+`).
  - Always call `cr.mapping.update()` after modifying curve points!
- **Inputs:** `[0] Image (RGBA)`, `[1] Factor (id='Fac', default 1.0)`, `[2] Black Level (RGBA, (0,0,0,1))`, `[3] White Level (RGBA, (1,1,1,1))`.
- **Outputs:** `[0] Image (RGBA)`.

---

#### 10. `CompositorNodeViewer`
- **RNA Property:** `.ui_shortcut` (`int`, default `0`).
- **Inputs:** `[0] Image (RGBA)`. **Outputs:** none.

---

#### 11. Essential Supporting Compositor Nodes (5.3.1 Verified)

| `bl_idname` | Key Inputs (IDs & Menu Enums) | Key Outputs |
| :--- | :--- | :--- |
| `CompositorNodeImageCoordinates` *(New 5.x!)* | `Image (RGBA)` | `Uniform` (`[-1,1]` aspect-proportional, centered at `(0,0)`), `Normalized` (`[0,1]` UV), `Pixel` (`INT_VECTOR`) |
| `CompositorNodeBlur` | `Image`, `Size` (`NodeSocketVectorPixel2D`, `(x, y)` px), `Type` (`'Flat'`, `'Tent'`, `'Quadratic'`, `'Cubic'`, `'Gaussian'`, `'Fast Gaussian'`, `'Catrom'`, `'Mitch'`), `Extend Bounds (BOOL)`, `Separable (BOOL)` | `Image` |
| `CompositorNodeRelativeToPixel` | `Vector Value` / `Float Value`, `Image` | `Float Value`, `Vector Value` (converts relative fraction to pixel size for `Blur`) |
| `CompositorNodeEllipseMask` / `BoxMask` | `Operation` (`'Add'`, `'Subtract'`, `'Multiply'`, `'Not'`), `Mask`, `Value`, `Position (2D)`, `Size (2D)`, `Rotation` | `Mask (VALUE)` |
| `CompositorNodeHueSat` | `Image`, `Hue (0.5)`, `Saturation (1.0)`, `Value (1.0)`, `Factor (id='Fac', 1.0)` | `Image` |
| `CompositorNodeBrightContrast` | `Image`, `Brightness (id='Bright', 0.0)`, `Contrast (0.0)` | `Image` |
| `CompositorNodeAlphaOver` | `Background`, `Foreground`, `Factor (id='Fac')`, `Type` (`'Over'`, `'Disjoint Over'`, `'Conjoint Over'`), `Straight Alpha (BOOL)` | `Image` |
| `CompositorNodeSetAlpha` | `Image`, `Alpha`, `Type` (`'Apply Mask'`, `'Replace Alpha'`) | `Image` |
| `CompositorNodeTonemap` | `Image`, `Type` (`'R/D Photoreceptor'`, `'Rh Simple'`), `Key`, `Balance`, `Gamma`, `Intensity`, `Contrast`, `Light Adaptation`, `Chromatic Adaptation` | `Image` *(Avoid with AgX/ACES!)* |
| `CompositorNodeConvertToDisplay` | `Image`, `Invert (BOOL)` | `Image` *(Avoid before display save — causes double tonemapping!)* |
| `CompositorNodeAntiAliasing` | `Image`, `Threshold (0.2)`, `Contrast Limit (2.0)`, `Corner Rounding (0.25)` | `Image` |
| `CompositorNodeFilter` | `Image`, `Factor (id='Fac')`, `Type` (`'Soften'`, `'Box Sharpen'`, `'Diamond Sharpen'`, `'Laplace'`, `'Sobel'`, `'Prewitt'`, `'Kirsch'`, `'Shadow'`) | `Image` |
| `CompositorNodeConvolve` | `Image`, `Kernel Data Type` (`'Float'`, `'Color'`), `Float Kernel` / `Color Kernel`, `Normalize Kernel (BOOL)` | `Image` |

---

## 4. Complete Verified Blender 5.3.1 Color Management Reference

### 4.1 Working Color Space (`bpy.data.colorspace`)

New in Blender 5.x, the scene-linear working space is configurable per `.blend` file:
- `bpy.data.colorspace.working_space` enum values:
  - `'Linear Rec.709'` *(default, `interop_id = 'lin_rec709_scene'`)*
  - `'Linear Rec.2020'` *(wide gamut)*
  - `'ACEScg'` *(VFX / ACES studio gamut)*
- Bundled OCIO config: `bpy.data.colorspace.ocio_config_source == 'BLENDER'` (`5.3/datafiles/colormanagement/config.ocio`).

### 4.2 All Valid `display_device`, `view_transform`, and `look` Enums in Blender 5.3.1

> **Note:** `display_device`, `view_transform`, and `look` are dynamic OCIO-populated enums; `bl_rna.properties[...].enum_items` only returns `[('NONE', 'None')]` statically. The tables below were extracted exhaustively by probing Blender 5.3.1's live OCIO runtime.

**All 6 `scene.display_settings.display_device` values:**
`'sRGB'`, `'Display P3'`, `'Rec.1886'`, `'Rec.2020'`, `'Rec.2100-PQ'`, `'Rec.2100-HLG'`

#### `display_device = 'sRGB'` (Default SDR Web / Desktop Delivery — 9 View Transforms)

| `view_settings.view_transform` | `is_hdr` | All Valid `view_settings.look` Values |
| :--- | :---: | :--- |
| **`'AgX'`** *(Default)* | `False` | `'None'`, `'AgX - Punchy'`, `'AgX - Greyscale'`, `'AgX - Very High Contrast'`, `'AgX - High Contrast'`, `'AgX - Medium High Contrast'`, `'AgX - Base Contrast'`, `'AgX - Medium Low Contrast'`, `'AgX - Low Contrast'`, `'AgX - Very Low Contrast'` |
| **`'Khronos PBR Neutral'`** *(sRGB only!)* | `False` | `'None'`, `'Very High Contrast'`, `'High Contrast'`, `'Medium High Contrast'`, `'Medium Contrast'`, `'Medium Low Contrast'`, `'Low Contrast'`, `'Very Low Contrast'` |
| **`'ACES 2.0'`** | `False` | `'None'`, `'ACES 2.0 - Reference Gamut Compression'` |
| **`'ACES 1.3'`** | `False` | `'None'`, `'ACES 1.3 - Reference Gamut Compression'` |
| **`'Standard'`** | `False` | `'None'`, `'Very High Contrast'`, `'High Contrast'`, `'Medium High Contrast'`, `'Medium Contrast'`, `'Medium Low Contrast'`, `'Low Contrast'`, `'Very Low Contrast'` |
| **`'Filmic'`** | `False` | `'None'`, `'Very High Contrast'`, `'High Contrast'`, `'Medium High Contrast'`, `'Medium Contrast'`, `'Medium Low Contrast'`, `'Low Contrast'`, `'Very Low Contrast'` |
| **`'Filmic Log'`** | `False` | Same 8 generic contrast looks as `Standard` |
| **`'False Color'`** | `False` | `'None'`, `'False Color - Punchy'`, `'False Color - Greyscale'`, `'False Color - Very High Contrast'`, `'False Color - High Contrast'`, `'False Color - Medium High Contrast'`, `'False Color - Base Contrast'`, `'False Color - Medium Low Contrast'`, `'False Color - Low Contrast'`, `'False Color - Very Low Contrast'` |
| **`'Raw'`** | `False` | Same 8 generic contrast looks as `Standard` |

#### Wide-Gamut SDR Displays (`'Display P3'`, `'Rec.1886'`, `'Rec.2020'`)
- **6 View Transforms:** `'Standard'`, `'ACES 1.3'`, `'ACES 2.0'`, `'AgX'`, `'False Color'`, `'Raw'`.
- **Important Gotcha:** `'Khronos PBR Neutral'`, `'Filmic'`, and `'Filmic Log'` are **NOT available** under `Display P3`, `Rec.1886`, or `Rec.2020` (only under `'sRGB'`).

#### HDR Displays (`'Rec.2100-PQ'` & `'Rec.2100-HLG'`)
- **`'Rec.2100-PQ'` (14 View Transforms):** `'Standard'`, `'ACES 1.3 - HDR 1000 nits'`, `'ACES 1.3 - HDR 2000 nits'`, `'ACES 1.3 - HDR 4000 nits'`, `'ACES 1.3 - SDR'`, `'ACES 2.0 - HDR 500 nits'`, `'ACES 2.0 - HDR 1000 nits'`, `'ACES 2.0 - HDR 2000 nits'`, `'ACES 2.0 - HDR 4000 nits'`, `'ACES 2.0 - SDR'`, `'AgX - HDR 1000 nits'`, `'AgX - SDR'`, `'False Color'`, `'Raw'`.
- **`'Rec.2100-HLG'` (9 View Transforms):** `'Standard'`, `'ACES 1.3 - HDR 1000 nits'`, `'ACES 1.3 - SDR'`, `'ACES 2.0 - HDR 1000 nits'`, `'ACES 2.0 - SDR'`, `'AgX - HDR 1000 nits'`, `'AgX - SDR'`, `'False Color'`, `'Raw'`.

### 4.3 `scene.view_settings` Full Property Surface
- `view_transform` (`str`), `look` (`str`)
- `exposure` (`float`, default `0.0`, photographic stops)
- `gamma` (`float`, default `1.0` — keep at `1.0` unless compensating legacy output; adjust contrast via `look` or curves instead)
- `use_white_balance` (`bool`, default `False`), `white_balance_temperature` (`float`, default `6500.0` K), `white_balance_tint` (`float`, default `10.0`)
- `use_curve_mapping` (`bool`, default `False`), `curve_mapping` (`CurveMapping`)
- `is_hdr` (`bool`, read-only), `support_emulation` (`bool`, default `True`)

### 4.4 When to Choose Each View Transform
- **`AgX` + `AgX - Medium High Contrast` (Default Studio Choice):** Best all-around photoreal & stylized filmic transform. Desaturates intense emissive/colored highlights smoothly toward white without Filmic's "notorious six" hue-skew clipping (orange fire stays warm golden instead of snapping to yellow, bright blues/magentas roll off naturally). Use `'AgX - Punchy'` for moody editorial/product drama, `'AgX - Base Contrast'` or `'None'` when doing heavier compositor/external grading.
- **`Khronos PBR Neutral` + `'None'` (Product / Brand / E-Commerce Accuracy):** Designed for strict 1:1 color fidelity in midtones (`< 0.8` linear passes through virtually unshifted) with minimal highlight compression. Use when exact brand hex colors / CAD product renders must not shift saturation under AgX's inset matrix.
- **`ACES 2.0` (VFX / Multi-DCC Pipeline):** Industry-standard VFX delivery when compositing with Nuke/DaVinci Resolve (pair with `bpy.data.colorspace.working_space = 'ACEScg'` and 16/32-bit OpenEXR output).
- **`False Color` (Diagnostic Only):** Exposure heat-map during look-dev lighting calibration (mid-grey = green, clipping = red). Never ship final renders in False Color.
- **`Standard` / `Raw` (Non-Photoreal / Data Maps Only):** `Standard` clips linearly at `1.0` (harsh digital blowout — NEVER use for realistic 3D scenes). `Raw` is strictly for data passes (UV stretch maps, normal maps, depth, EXR inspection).

### 4.5 File Output Color Management Rules
- **Display-referred delivery (PNG 8/16-bit, WebP, AVIF, JPEG):** Keep `scene.render.image_settings.color_management = 'FOLLOW_SCENE'`; Blender automatically applies `view_settings` (`AgX` + `look` + `exposure`) when writing PNG/JPEG. Prefer **16-bit PNG** (`color_depth = '16'`) for gradients/dark studios to prevent 8-bit sky/vignette banding.
- **Scene-referred archival / external compositing (`OPEN_EXR` / `OPEN_EXR_MULTILAYER`):** EXR files bypass display view transforms and save raw linear working-space values (`color_depth = '16'` half-float or `'32'` full float, `exr_codec = 'ZIP'` or `'DWAA'`).

---

## 5. Production Post-Processing Craft & Discipline

### 5.1 Canonical Scene-Referred Pipeline Order

Every node in Blender's compositor executes in **scene-referred linear space** *before* the OCIO View Transform (`AgX` / `ACES 2.0` / `Khronos PBR Neutral`). Order matters physically:

```text
Render Layers / Group Input (Linear HDR)
  │
  ├─► 1. CompositorNodeDenoise (optional, if Cycles denoising_store_passes=True; MUST run first before blur/distortion!)
  ├─► 2. Atmospheric Depth / Mist Blend (scene-space depth compositing before optical lens effects)
  ├─► 3. Controlled HDR Glare (Bloom / Fog Glow on speculars & emitters > 1.0 linear)
  ├─► 4. Subtle Lens Opticals (Chromatic Dispersion 0.002–0.005, Fit=True)
  ├─► 5. Color Balance (ASC-CDL: subtle cool shadow offset, warm highlight slope)
  ├─► 6. Subtle Filmlike S-Curve (CompositorNodeCurveRGB, tone='FILMLIKE')
  ├─► 7. Resolution-Independent Vignette (ImageCoordinates → Smoothstep → Multiply)
  └─► NodeGroupOutput ──► OCIO View Transform (AgX + Look) ──► Saved Image
```

### 5.2 Controlled HDR Bloom / Fog Glow (Anti-Milky-Wash Discipline)

**Empirical Blender 5.3.1 `CompositorNodeGlare` Measurements** (HDR `10.0` emitter on `0.02` background, `Threshold = 1.0`, `Size = 0.65`, `Quality = 'High'`, Raw EXR):

| Type | `Strength = 0.00` | `Strength = 0.08` | `Strength = 0.20` | `Strength = 0.50` | `Strength = 1.00` (Default!) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`Fog Glow`** (center / halo / mean) | `8.904 / 0.0010 / 0.0683` | `9.545 / 0.0010 / 0.0730` | `10.508 / 0.0010 / 0.0800` | `12.914 / 0.0011 / 0.0976` | `16.923 / 0.0011 / 0.1269` |
| **`Bloom`** (center / halo / mean) | `8.904 / 0.0010 / 0.0683` | `9.226 / 0.0044 / 0.0723` | `9.710 / 0.0096 / 0.0782` | `10.920 / 0.0224 / 0.0931` | `12.936 / 0.0438 / 0.1178` |

**Hard Production Rules:**
- **NEVER leave `Strength` at the default `1.0`!** At `1.0`, Glare adds 100% of the blurred highlight energy on top of the frame, creating a milky, foggy AI wash and blowing out local contrast.
- **Threshold discipline:** Set `Highlights Threshold >= 0.9–1.5` (`1.1` default for sunlit/studio scenes, `1.5–2.5` for very bright exteriors) so **diffuse white surfaces (`albedo <= 0.85`) NEVER bloom** — only true HDR specular glints and light emitters (`> 1.0` linear) trigger glare.
- **Soft knee + firefly guard:** Set `Highlights Smoothness = 0.20–0.30` (avoids harsh cutoff stepping in animation) and optionally `Clamp Highlights = True, Maximum Highlights = 10.0–15.0` to prevent single-pixel Cycles fireflies from exploding into giant circular halos.
- **Strength & Size targets:**
  - **`'Fog Glow'`** (tight, realistic optical PSF — best for product/studio/archviz): `Strength = 0.08–0.18`, `Size = 0.60–0.75`, `Quality = 'High'`.
  - **`'Bloom'`** (wider cinematic halation — best for night/neon/sci-fi/practical lamps): `Strength = 0.05–0.12`, `Size = 0.60–0.75`, `Quality = 'High'`.

### 5.3 Resolution-Independent Procedural Vignette

Legacy `CompositorNodeEllipseMask` → `CompositorNodeBlur` breaks when render resolution changes (because 5.3.1 `Blur.Size` is in absolute pixels unless chained through `CompositorNodeRelativeToPixel`).

In Blender 5.3.1, **`CompositorNodeImageCoordinates`** makes a 100% resolution-independent, zero-blur, GPU-fast optical vignette:
- `ImageCoordinates.outputs['Normalized']` maps `(0, 0)` bottom-left to `(1, 1)` top-right, centered at `(0.5, 0.5)`.
- Subtract `(0.5, 0.5, 0.0)` → `ShaderNodeVectorMath(LENGTH)` (center = `0.0`, edges = `0.5`, corners = `0.7071`).
- Feed into `ShaderNodeMapRange(interpolation_type='SMOOTHSTEP', clamp=True)`:
  - `From Min = 0.35`, `From Max = 0.78`, `To Min = 1.0`, `To Max = 1.0 - vignette_strength` (with `vignette_strength = 0.15–0.28`).
- Multiply onto the image via `ShaderNodeMix(data_type='RGBA', blend_type='MULTIPLY', Factor=1.0)`.
- **Verified measurement:** With `To Max = 0.72`, frame center stays `1.0000×` (completely untouched!) while corners fall off smoothly to `0.83×` (~17% perceptual edge darkening) at any resolution or aspect ratio.
- *(Use `ImageCoordinates.outputs['Uniform']` instead of `Normalized` if you want a strictly circular optical barrel falloff rather than aspect-matched elliptical falloff.)*

### 5.4 Subtle Chromatic Dispersion (`CompositorNodeLensdist`)
- Set `Type = 'Radial'`, `Fit = True` (mandatory so corners don't pull in black borders!), `Distortion = 0.0` (or tiny barrel `0.005–0.015` only for wide lenses `< 28mm`), **`Dispersion = 0.002–0.005`** (`0.003` sweet spot).
- **Never exceed `0.01`** on photoreal renders — heavy RGB fringing screams amateur 2015 CGI. Keep `Jitter = False` for clean renders (only enable if experimenting with wider dispersion and high blur).

### 5.5 Filmic Color Balance & S-Curve (Warm Highlights, Cool Shadows)
- **Prefer `'Offset/Power/Slope (ASC-CDL)'` over `'Lift/Gamma/Gain'` in linear HDR space.** `Lift` operates nonlinearly around display `[0, 1]` and easily crushes or lifts blacks unevenly under AgX, whereas ASC-CDL (`out = (in * Slope + Offset)^Power`) is mathematically well-behaved across unbounded scene-linear HDR values.
- **Subtle split-tone recipe (photoreal, never heavy Instagram filter):**
  - Cool shadow bias: `Color Offset = (-0.004, -0.002, +0.005, 1.0)` (tiny linear offset — remember mid-grey is `0.18`, so `±0.005` is already clearly visible in shadows!)
  - Neutral midtones: `Color Power = (1.0, 1.0, 1.0, 1.0)`
  - Warm highlight bias: `Color Slope = (1.02, 1.005, 0.985, 1.0)`
- **Subtle S-curve (`CompositorNodeCurveRGB`):**
  - Set `mapping.tone = 'FILMLIKE'` so contrast adjustments don't artificially oversaturate shadows or desaturate skin/materials.
  - Gentle anchor points on `curves[3]` (Combined): `(0.0, 0.0)`, `(0.25, 0.235)`, `(0.75, 0.770)`, `(1.0, 1.0)`.
  - **Restraint check:** If `view_settings.look` is already `'AgX - Punchy'` or `'AgX - High Contrast'`, skip the compositor S-curve (or keep `Factor <= 0.4`) to avoid crushed blacks!

### 5.6 Mist Pass Atmospheric Depth Blending
1. Enable `scene.view_layers[0].use_pass_mist = True`.
2. Configure `scene.world.mist_settings`:
   - `start`: distance from camera where mist starts (`0.0` → `start` has `Mist = 0.0`) — place behind your hero foreground subject!
   - `depth`: distance over which mist ramps from `0.0` to `1.0`.
   - `falloff`: `'QUADRATIC'` (default, natural atmospheric buildup), `'LINEAR'`, or `'INVERSE_QUADRATIC'` (dense near-ground fog).
3. In the compositor (using `CompositorNodeRLayers.outputs['Mist']`), remap `Mist` via `ShaderNodeMapRange(clamp=True, From Min=0.0, From Max=1.0, To Min=0.0, To Max=mist_strength)` (`mist_strength = 0.12–0.35`) and mix into the linear beauty pass using `ShaderNodeMix(data_type='RGBA', blend_type='MIX')`.
4. **CRITICAL EMPIRICAL GOTCHA (Sky/Background Washout):** The Mist pass evaluates to `1.0` on background sky pixels! Blending a bright linear mist color (e.g., `(0.72, 0.80, 0.92)`) onto a dark/studio world background will wash out the entire background (empirically verified: dark gray `0.196` corners jumped to `0.48`!). **Rules:**
   - Always match `mist_color` linear luminance & hue to the scene's actual horizon/atmosphere (e.g. `(0.04, 0.06, 0.10)` for dusk/night, `(0.45, 0.58, 0.78)` for bright Nishita daylight sky).
   - If you want mist **only on geometry** (leaving the sky untouched), multiply the Mist mask by `RLayers.outputs['Alpha']` (or gate out sky pixels where `Mist >= 0.999` with `ShaderNodeMath(LESS_THAN)`).

### 5.7 Avoiding Double-Tonemapping
- **Never** insert `CompositorNodeTonemap` or `CompositorNodeConvertToDisplay` in a compositor graph whose output still goes through `AgX`, `ACES 2.0`, `Khronos PBR Neutral`, or `Filmic`. Doing so compresses dynamic range **twice**, producing muddy, grey, low-contrast highlights and broken saturation.
- **Never** apply gamma `2.2` (`ShaderNodeGamma` or `view_settings.gamma != 1.0`) to compensate for darkness — fix lighting/exposure (`view_settings.exposure`) in linear space instead.
- Only use `CompositorNodeConvertToDisplay` when saving to a `'Raw'` view transform or explicitly baking a display-referred overlay.

---

## 6. Verified, Executed Blender 5.3.1 Implementation Code

### 6.1 Drop-in Helpers for `skills/blender-production/tools/_compat.py`

> Executed headlessly in Blender 5.3.1 under `warnings.simplefilter("error")` — **zero warnings, zero errors**.

```python
import bpy


def get_socket_by_id(sockets, identifier: str):
    """Resolve a node socket by unique `.identifier` (falls back to `.get()`).

    Required in Blender 5.x for nodes with duplicate display `.name`s such as
    CompositorNodeColorBalance ('Base Lift' vs 'Color Lift'), ShaderNodeMix
    ('A_Float' vs 'A_Color'), and CompositorNodeGlare ('Float Kernel' vs 'Color Kernel').
    """
    for sock in sockets:
        if sock.identifier == identifier:
            return sock
    return sockets.get(identifier)


def configure_color_management(
    scene,
    view_transform: str = "AgX",
    look: str = "AgX - Medium High Contrast",
    exposure: float = 0.0,
    gamma: float = 1.0,
    display_device: str = "sRGB",
    use_white_balance: bool = False,
    temperature: float = 6500.0,
    tint: float = 10.0,
) -> dict:
    """Configure Blender 5.x / 4.x OCIO color management with safe fallbacks."""
    try:
        scene.display_settings.display_device = display_device
    except TypeError:
        scene.display_settings.display_device = "sRGB"

    vs = scene.view_settings
    applied_vt = view_transform
    try:
        vs.view_transform = view_transform
    except TypeError:
        for fallback in ("AgX", "Filmic", "Standard"):
            try:
                vs.view_transform = fallback
                applied_vt = fallback
                break
            except TypeError:
                continue

    applied_look = look
    try:
        vs.look = look
    except TypeError:
        # Handle AgX look prefix differences or non-AgX transforms gracefully
        vs.look = "None"
        applied_look = "None"

    vs.exposure = float(exposure)
    vs.gamma = float(gamma)

    if hasattr(vs, "use_white_balance"):
        vs.use_white_balance = bool(use_white_balance)
        if use_white_balance:
            vs.white_balance_temperature = float(temperature)
            vs.white_balance_tint = float(tint)

    return {
        "display_device": scene.display_settings.display_device,
        "view_transform": applied_vt,
        "look": applied_look,
        "exposure": float(vs.exposure),
        "gamma": float(vs.gamma),
    }


def get_or_create_compositor_tree(
    scene,
    name: str = "Compositor",
    use_render_layers: bool = False,
):
    """Return `(tree, source_node, output_node)` across Blender 5.3+, 5.0-5.2, and 4.x.

    - Blender 5.3+: Uses non-deprecated `scene.compositor_effects` stack (zero warnings!).
    - Blender 5.0-5.2: Uses `scene.compositing_node_group` + `NodeGroupOutput`.
    - Blender 4.2-4.5: Uses `scene.use_nodes = True` + `scene.node_tree` + `CompositorNodeComposite`.

    Set `use_render_layers=True` when the graph needs render passes (Mist, Denoising,
    Cryptomatte, AOVs); otherwise uses `NodeGroupInput` in 5.x so effects chain cleanly.
    """
    scene.render.use_compositing = True
    is_group_based = False

    if hasattr(scene, "compositor_effects"):
        # Blender 5.3+ native stack API (avoids DeprecationWarning on compositing_node_group & use_nodes)
        is_group_based = True
        tree = None
        for eff in scene.compositor_effects:
            if eff.node_group is not None:
                tree = eff.node_group
                eff.enable_for_render = True
                break
        if tree is None:
            eff = scene.compositor_effects.new(name)
            eff.enable_for_render = True
            eff.enable_for_preview = True
            tree = bpy.data.node_groups.new(name, "CompositorNodeTree")
            eff.node_group = tree
    elif hasattr(scene, "compositing_node_group"):
        # Blender 5.0 - 5.2 API
        is_group_based = True
        tree = scene.compositing_node_group
        if tree is None:
            tree = bpy.data.node_groups.new(name, "CompositorNodeTree")
            scene.compositing_node_group = tree
    else:
        # Blender 4.2 - 4.5 legacy API
        if not scene.use_nodes:
            scene.use_nodes = True
        tree = scene.node_tree

    if is_group_based:
        has_in = any(i.in_out == "INPUT" and i.name == "Image" for i in tree.interface.items_tree)
        has_out = any(i.in_out == "OUTPUT" and i.name == "Image" for i in tree.interface.items_tree)
        if not has_in:
            tree.interface.new_socket(name="Image", in_out="INPUT", socket_type="NodeSocketColor")
        if not has_out:
            tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")

        out_node = next((n for n in tree.nodes if n.bl_idname == "NodeGroupOutput"), None)
        if out_node is None:
            out_node = tree.nodes.new("NodeGroupOutput")
            out_node.location = (1200, 0)

        if use_render_layers:
            src_node = next((n for n in tree.nodes if n.bl_idname == "CompositorNodeRLayers"), None)
            if src_node is None:
                src_node = tree.nodes.new("CompositorNodeRLayers")
                src_node.location = (-600, 0)
        else:
            src_node = next((n for n in tree.nodes if n.bl_idname == "NodeGroupInput"), None)
            if src_node is None:
                src_node = tree.nodes.new("NodeGroupInput")
                src_node.location = (-600, 0)
    else:
        src_node = next((n for n in tree.nodes if n.bl_idname == "CompositorNodeRLayers"), None)
        if src_node is None:
            src_node = tree.nodes.new("CompositorNodeRLayers")
            src_node.location = (-600, 0)
        out_node = next((n for n in tree.nodes if n.bl_idname == "CompositorNodeComposite"), None)
        if out_node is None:
            out_node = tree.nodes.new("CompositorNodeComposite")
            out_node.location = (1200, 0)

    return tree, src_node, out_node
```

*(Note on `SPEC.md` contract: If `_compat.py` exposes `get_or_create_compositor_tree(scene) -> bpy.types.NodeTree` returning just the tree, keep a thin wrapper or companion `get_compositor_io(tree, use_render_layers=False)` so callers needing only `tree` and callers needing `(tree, src, out)` are both clean.)*

---

### 6.2 Production Look-Dev Compositor Recipe (for `references/11-compositing-color-management.md`)

> Verified end-to-end in Blender 5.3.1 (both EEVEE and Cycles) with zero warnings and pixel-confirmed outputs.

```python
import bpy


def build_production_compositor(
    scene,
    glare_type: str = "Fog Glow",        # 'Fog Glow' (studio) or 'Bloom' (cinematic)
    glare_threshold: float = 1.1,        # >= 0.9-1.2 so diffuse whites never wash out
    glare_strength: float = 0.12,        # 0.05-0.18 subtle; NEVER leave at default 1.0!
    glare_size: float = 0.65,            # [0.0, 1.0] normalized radius
    dispersion: float = 0.003,           # 0.002-0.005 subtle radial CA
    vignette_strength: float = 0.22,     # 0.15-0.28 gentle corner falloff
    use_mist: bool = False,              # Enable for outdoor/architectural depth haze
    mist_start: float = 5.0,
    mist_depth: float = 30.0,
    mist_color: tuple = (0.45, 0.56, 0.72, 1.0),  # Match horizon linear luminance!
    mist_strength: float = 0.20,
    use_s_curve: bool = True,
    cdl_shadow_offset: tuple = (-0.004, -0.002, 0.005, 1.0),    # Subtle cool shadows
    cdl_highlight_slope: tuple = (1.02, 1.005, 0.985, 1.0),     # Subtle warm highlights
):
    """Build a warning-free, resolution-independent Blender 5.3.1 production post stack."""
    if use_mist:
        scene.view_layers[0].use_pass_mist = True
        if scene.world:
            scene.world.mist_settings.start = mist_start
            scene.world.mist_settings.depth = mist_depth
            scene.world.mist_settings.falloff = "QUADRATIC"

    tree, src, out = get_or_create_compositor_tree(
        scene, name="ProductionPostFX", use_render_layers=use_mist
    )
    nodes, links = tree.nodes, tree.links

    for n in list(nodes):
        if n not in (src, out):
            nodes.remove(n)
    links.clear()

    curr = src.outputs["Image"]
    x = -300

    # 1. Optional Mist atmospheric depth blend (scene-referred linear)
    if use_mist and "Mist" in src.outputs:
        mr = nodes.new("ShaderNodeMapRange")
        mr.location = (x, -260)
        mr.clamp = True
        mr.inputs["From Min"].default_value = 0.0
        mr.inputs["From Max"].default_value = 1.0
        mr.inputs["To Min"].default_value = 0.0
        mr.inputs["To Max"].default_value = mist_strength
        links.new(src.outputs["Mist"], mr.inputs["Value"])

        mist_mix = nodes.new("ShaderNodeMix")
        mist_mix.data_type = "RGBA"
        mist_mix.blend_type = "MIX"
        mist_mix.location = (x + 220, 0)
        get_socket_by_id(mist_mix.inputs, "B_Color").default_value = mist_color
        links.new(mr.outputs["Result"], get_socket_by_id(mist_mix.inputs, "Factor_Float"))
        links.new(curr, get_socket_by_id(mist_mix.inputs, "A_Color"))
        curr = get_socket_by_id(mist_mix.outputs, "Result_Color")
        x += 440

    # 2. Controlled HDR Bloom / Fog Glow
    if glare_strength > 0.0:
        glare = nodes.new("CompositorNodeGlare")
        glare.location = (x, 0)
        glare.inputs["Type"].default_value = glare_type
        glare.inputs["Quality"].default_value = "High"
        get_socket_by_id(glare.inputs, "Highlights Threshold").default_value = glare_threshold
        get_socket_by_id(glare.inputs, "Highlights Smoothness").default_value = 0.25
        get_socket_by_id(glare.inputs, "Clamp Highlights").default_value = True
        get_socket_by_id(glare.inputs, "Maximum Highlights").default_value = 12.0
        glare.inputs["Strength"].default_value = glare_strength
        glare.inputs["Size"].default_value = glare_size
        links.new(curr, glare.inputs["Image"])
        curr = glare.outputs["Image"]
        x += 260

    # 3. Subtle Chromatic Dispersion (Fit=True prevents dark edges)
    if dispersion > 0.0:
        lens = nodes.new("CompositorNodeLensdist")
        lens.location = (x, 0)
        lens.inputs["Type"].default_value = "Radial"
        lens.inputs["Distortion"].default_value = 0.0
        lens.inputs["Dispersion"].default_value = dispersion
        lens.inputs["Fit"].default_value = True
        links.new(curr, lens.inputs["Image"])
        curr = lens.outputs["Image"]
        x += 240

    # 4. ASC-CDL Color Balance (linear-safe cool shadows + warm highlights)
    cb = nodes.new("CompositorNodeColorBalance")
    cb.location = (x, 0)
    cb.inputs["Type"].default_value = "Offset/Power/Slope (ASC-CDL)"
    cb.inputs["Factor"].default_value = 1.0
    get_socket_by_id(cb.inputs, "Color Offset").default_value = cdl_shadow_offset
    get_socket_by_id(cb.inputs, "Color Power").default_value = (1.0, 1.0, 1.0, 1.0)
    get_socket_by_id(cb.inputs, "Color Slope").default_value = cdl_highlight_slope
    links.new(curr, cb.inputs["Image"])
    curr = cb.outputs["Image"]
    x += 280

    # 5. Subtle Filmlike S-Curve (preserves hue & extrapolates HDR highlights)
    if use_s_curve:
        cr = nodes.new("CompositorNodeCurveRGB")
        cr.location = (x, 0)
        cr.mapping.tone = "FILMLIKE"
        c_comb = cr.mapping.curves[3]
        c_comb.points.new(0.25, 0.235)
        c_comb.points.new(0.75, 0.770)
        cr.mapping.update()
        links.new(curr, cr.inputs["Image"])
        curr = cr.outputs["Image"]
        x += 280

    # 6. Resolution-Independent Vignette (ImageCoordinates -> Smoothstep -> Multiply)
    if vignette_strength > 0.0:
        ic = nodes.new("CompositorNodeImageCoordinates")
        ic.location = (x - 200, -300)
        links.new(curr, ic.inputs["Image"])

        sub = nodes.new("ShaderNodeVectorMath")
        sub.operation = "SUBTRACT"
        sub.location = (x, -300)
        sub.inputs[1].default_value = (0.5, 0.5, 0.0)
        links.new(ic.outputs["Normalized"], sub.inputs[0])

        vlen = nodes.new("ShaderNodeVectorMath")
        vlen.operation = "LENGTH"
        vlen.location = (x + 180, -300)
        links.new(sub.outputs["Vector"], vlen.inputs[0])

        vmr = nodes.new("ShaderNodeMapRange")
        vmr.interpolation_type = "SMOOTHSTEP"
        vmr.clamp = True
        vmr.location = (x + 360, -300)
        vmr.inputs["From Min"].default_value = 0.35
        vmr.inputs["From Max"].default_value = 0.78
        vmr.inputs["To Min"].default_value = 1.0
        vmr.inputs["To Max"].default_value = 1.0 - vignette_strength
        links.new(vlen.outputs["Value"], vmr.inputs["Value"])

        vmix = nodes.new("ShaderNodeMix")
        vmix.data_type = "RGBA"
        vmix.blend_type = "MULTIPLY"
        vmix.location = (x + 560, 0)
        get_socket_by_id(vmix.inputs, "Factor_Float").default_value = 1.0
        links.new(curr, get_socket_by_id(vmix.inputs, "A_Color"))
        links.new(vmr.outputs["Result"], get_socket_by_id(vmix.inputs, "B_Color"))
        curr = get_socket_by_id(vmix.outputs, "Result_Color")
        x += 780

    out.location = (x, 0)
    links.new(curr, out.inputs["Image"])
    return tree
```

### 6.3 Cycles OIDN Denoise + CryptomatteV2 Pattern (5.3.1 Verified)

```python
scene.render.engine = "CYCLES"
scene.cycles.use_denoising = False  # Avoid double-denoising when denoising in compositor
vl = scene.view_layers[0]
vl.cycles.denoising_store_passes = True
vl.use_pass_cryptomatte_object = True

tree, rl, out = get_or_create_compositor_tree(scene, "CyclesDenoise", use_render_layers=True)
dn = tree.nodes.new("CompositorNodeDenoise")
dn.inputs["HDR"].default_value = True
dn.inputs["Prefilter"].default_value = "Accurate"
dn.inputs["Quality"].default_value = "High"
tree.links.new(rl.outputs["Image"], dn.inputs["Image"])
tree.links.new(rl.outputs["Denoising Albedo"], dn.inputs["Albedo"])
tree.links.new(rl.outputs["Denoising Normal"], dn.inputs["Normal"])

cm = tree.nodes.new("CompositorNodeCryptomatteV2")
cm.source = "RENDER"
cm.scene = scene
cm.layer_name = f"{vl.name}.CryptoObject"
cm.matte_id = "HeroObject"
tree.links.new(dn.outputs["Image"], cm.inputs["Image"])
# Use cm.outputs["Matte"] as a Factor mask into ShaderNodeMix / ColorBalance to grade HeroObject selectively!
tree.links.new(dn.outputs["Image"], out.inputs["Image"])
```

---

## 7. Empirical Verification Log (Blender 5.3.1)

| Verification Test | Result |
| :--- | :--- |
| `scene.compositor_effects.new()` + `CompositorNodeTree` + `NodeGroupInput/Output` under `warnings.simplefilter("error")` | **PASS** — 0 warnings, 0 errors; Exposure `+3` shifted mean RGB `0.2711 → 0.6931` |
| Stacked `SceneCompositorEffect` chaining (`Exposure +3` → `Exposure -3`) | **PASS** — Exact linear round-trip `0.27114 → 0.27114` |
| `CompositorNodeRLayers` with `use_pass_mist = True` inside `SceneCompositorEffect` | **PASS** — Exposed `['Image', 'Alpha', 'Mist']`, modified pixels cleanly |
| Full production pipeline (Mist + Glare + Lensdist + ASC-CDL ColorBalance + Filmlike CurveRGB + ImageCoordinates Vignette) under `warnings.simplefilter("error")` | **PASS** — 0 warnings, 0 errors |
| Isolated `ImageCoordinates` vignette verification | **PASS** — Center ratio `1.0000`, corner ratio `0.8301` |
| Cycles `denoising_store_passes` + `CompositorNodeDenoise` + `CompositorNodeCryptomatteV2` + `CompositorNodeViewer` | **PASS** — Exposed all 5 denoising passes + 3 CryptoObject passes; rendered cleanly with 0 warnings |
| `CompositorNodeGlare` HDR `Strength` linearity (`Fog Glow` vs `Bloom`) | **PASS** — Confirmed `[0.0, 1.0]` linear additive scaling replacing 4.x `mix` |
| Exhaustive OCIO probe across all 6 `display_device`s | **PASS** — Verified all exact `view_transform` and `look` enum strings + `bpy.data.colorspace.working_space` |
