# Research 04/14 — Procedural Textures, Anti-Tiling & Weathering (Blender 5.3.1)

> **Scope:** Production procedural texturing in Shader Nodes for `skills/blender-production/tools/textures.py`
> (Tool 2 in `SPEC.md`): multi-scale layering, the post-Musgrave Noise node, Gabor/Voronoi/Wave/Brick,
> curvature and cavity masks, triplanar/box projection, hex-tiling, reoriented normal mapping (RNM),
> Bump vs Normal Map vs Displacement, and headless Cycles baking.
>
> **Verification standard:** Every `bl_idname`, enum, socket name/identifier/index and material property
> in this file was dumped from **Blender 5.3.1** (hash `6dba84d904e6`, build 2026-12-08), using
> `/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup --python …`.
> All nine blueprints in §8 were **built and rendered in Cycles** in that build, and were baked headless.
> The hex-tiling and RNM node math was checked numerically against reference formulas (§6, §7).
> Markers: ✓ VERIFIED (run in 5.3.1) · ? INFERRED (docs/literature, not run) · ✗ UNCERTAIN.
>
> **On "TexelAtlas":** The brief names `hex-tiling`, `triplanar-mapping`, `weathering-simulation` and
> `reoriented-normal-mapping` as TexelAtlas methods. A web search found no public project with that name.
> I treated the four names as topic labels and traced each one to its primary literature (see §12).
> `CREDITS.md` should cite those papers, not "TexelAtlas", until someone gives a real source for that name.

---

## 0. TL;DR — the ten facts that break naive scripts

1. ✓ **`ShaderNodeTexMusgrave` no longer exists** (`nodes.new` raises `Node type ShaderNodeTexMusgrave undefined`).
   Use `ShaderNodeTexNoise.noise_type ∈ {'MULTIFRACTAL','RIDGED_MULTIFRACTAL','HYBRID_MULTIFRACTAL','FBM','HETERO_TERRAIN'}`.
   Set `normalize=False` when you want classic, un-normalized Musgrave output.
2. ✓ **`ShaderNodeMix`'s float `Factor` defaults to 1.0** in a node created from Python, so it outputs B, not a 50/50 blend.
   Always set `Factor` explicitly.
3. ✓ **`ShaderNodeMix` has 10 inputs and 4 outputs, with duplicated display names** (`A`, `B`, `Factor`, `Result`).
   Set `data_type` first. Then address sockets by **identifier**: `Factor_Float`, `A_Color`/`B_Color`, `Result_Color`, and so on.
   In 5.3.1, `node.inputs['A']` resolves to the *available* socket. `node.inputs['A_Color']` raises `KeyError`, because identifiers are
   **not** valid string keys. Use an identifier-scan helper (§1.2).
4. ✓ **New materials already have a node tree** (`Principled BSDF` + `Material Output`), and `mat.use_nodes` is already `True`.
   Assigning to `use_nodes` emits `DeprecationWarning: 'Material.use_nodes' is expected to be removed in Blender 6.0`.
   Only set it when `mat.node_tree is None` (4.x).
5. ✓ **`mat.displacement_method` lives on the Material** (`'BUMP'|'DISPLACEMENT'|'BOTH'`), not on `mat.cycles`.
   `scene.cycles.feature_set` **no longer exists** (adaptive subdivision is no longer experimental).
   Adaptive dicing is set on the **Subdivision Surface modifier**: `use_adaptive_subdivision`,
   `adaptive_space ∈ {'PIXEL','OBJECT'}`, `adaptive_pixel_size`, `adaptive_object_edge_length`.
6. ✓ **`ShaderNodeTexGabor` exists** (`gabor_type ∈ {'2D','3D'}`). Both orientation inputs have the *display name*
   `Orientation`; their identifiers are `'Orientation 2D'` (float, radians) and `'Orientation 3D'` (vector).
   The `Value` output is **signed** (≈ −1…1), so remap it before using it as a mask.
7. ✓ **`ShaderNodeBump` gained `Filter Width`** (index 2, default 0.1): `Strength[0] Distance[1] Filter Width[2] Height[3] Normal[4]`.
   **`ShaderNodeNormalMap` gained `convention ∈ {'OPENGL','DIRECTX'}`** (no green-channel invert hack needed) **and `base ∈ {'ORIGINAL','DISPLACED'}`**.
8. ✓ **Bevel and Geometry ▸ Pointiness are Cycles-only.** In EEVEE, `1−dot(Bevel,N)` measured exactly 0 and Pointiness a constant 0.5.
   ✓ **The Bevel-node edge mask also needs HARD edges** (flat shading or sharp/auto-smooth edges). On a smooth-shaded cube it measured
   exactly 0 in Cycles, and on a mesh that already has a geometric Bevel modifier it was ≤ 0.026 (§10.2).
   ✓ **`AO(inside=True)` works in Cycles and EEVEE** and also works on pre-beveled meshes. Use it as the default edge source,
   max-combined with Bevel. For game export, **bake the masks** (§9).
9. ✓ **Baking `DIFFUSE` + `pass_filter={'COLOR'}` gives black for metals and for transmissive glass** (neither has a diffuse lobe).
   To bake albedo for metallic materials, temporarily wire Base Color into an Emission shader and bake `EMIT`.
10. ✓ **Procedural 3D noise never tiles**, so tiling is only a problem for **image textures and lattice patterns**
    (Brick, Checker, Voronoi grids, weave). For images, use the verified hex-tiling group (§6) or BOX projection (§5.3).

---

## 1. Verified Blender 5.3.1 node API reference

### 1.1 Texture nodes (inputs listed as `index 'Name' (identifier if different) default`)

**`ShaderNodeTexNoise`** ✓ — label "Noise Texture"
- props: `noise_dimensions ∈ {'1D','2D','3D','4D'}` (default `'3D'`), `noise_type ∈ {'MULTIFRACTAL','RIDGED_MULTIFRACTAL','HYBRID_MULTIFRACTAL','FBM','HETERO_TERRAIN'}` (default `'FBM'`), `normalize` (bool, default `True`).
- in: `0 Vector · 1 W · 2 Scale=5 · 3 Detail=2 · 4 Roughness=0.5 · 5 Lacunarity=2 · 6 Offset=0 · 7 Gain=1 · 8 Distortion=0`
- out: `0 'Factor' (id 'Fac') · 1 Color`. **Note:** the display name is `Factor` and the identifier is `Fac`. Both `outputs['Fac']` and `outputs['Factor']` work.
- Enabled inputs by type (measured):
  | noise_type | Offset (6) | Gain (7) |
  |---|---|---|
  | FBM, MULTIFRACTAL | – | – |
  | HETERO_TERRAIN | ✓ | – |
  | RIDGED_MULTIFRACTAL, HYBRID_MULTIFRACTAL | ✓ | ✓ |
- `W` is enabled only for the 1D and 4D dimensions. `Detail` has no hard max (the soft max is 10000; ? the kernel clamps it to ~15 octaves, per the docs, not measured).
- `normalize` only affects FBM. Ridged, hybrid and hetero outputs are **not** in [0,1]. With `Offset=1, Gain=2` the raw ridged output reached ~0–1.4 in our tests, so always pass it through **Map Range**.

**`ShaderNodeTexGabor`** ✓ (new in 4.3) — label "Gabor Texture"
- props: `gabor_type ∈ {'2D','3D'}`.
- in: `0 Vector · 1 Scale=5 · 2 Frequency=2 · 3 Anisotropy=1 (hard 0..1) · 4 'Orientation' (id 'Orientation 2D', float rad, 0.7854) · 5 'Orientation' (id 'Orientation 3D', vector (√2,√2,0), enabled only in 3D)`
- out: `0 Value (signed) · 1 Phase · 2 Intensity`.
- Use: oriented, band-limited streak noise. This is the best primitive for **brushed metal, hairline scratches, wood fibre and anisotropic fabric**.
  `Anisotropy=1` means fully directional. `Frequency` sets the stripe density inside each kernel, and `Scale` sets the kernel density.

**`ShaderNodeTexVoronoi`** ✓
- props: `voronoi_dimensions ∈ {'1D','2D','3D','4D'}`, `distance ∈ {'EUCLIDEAN','MANHATTAN','CHEBYCHEV','MINKOWSKI'}`, `feature ∈ {'F1','F2','SMOOTH_F1','DISTANCE_TO_EDGE','N_SPHERE_RADIUS'}`, `normalize` (default **False**).
- in: `0 Vector · 1 W · 2 Scale=5 · 3 Detail=0 · 4 Roughness=0.5 · 5 Lacunarity=2 · 6 Smoothness=1 · 7 Exponent=0.5 · 8 Randomness=1`
- out: `0 Distance · 1 Color · 2 Position · 3 W · 4 Radius`
- Enabled sockets by feature (measured):
  | feature | extra inputs | outputs |
  |---|---|---|
  | F1 / F2 | Detail, Roughness, Lacunarity | Distance, Color, Position |
  | SMOOTH_F1 | + Smoothness (6) | Distance, Color, Position |
  | DISTANCE_TO_EDGE | Detail, Roughness, Lacunarity | **Distance only** |
  | N_SPHERE_RADIUS | Scale, Randomness only | **Radius only** |
  | distance='MINKOWSKI' | + Exponent (7) | — |
- `Detail` > 0 adds fractal Voronoi octaves (4.0+). Use it for multi-scale cracks and stone aggregate.

**`ShaderNodeTexWave`** ✓
- props: `wave_type ∈ {'BANDS','RINGS'}`, `bands_direction ∈ {'X','Y','Z','DIAGONAL'}`, `rings_direction ∈ {'X','Y','Z','SPHERICAL'}`, `wave_profile ∈ {'SIN','SAW','TRI'}`.
- in: `0 Vector · 1 Scale=5 · 2 Distortion=0 · 3 Detail=2 · 4 Detail Scale=1 · 5 Detail Roughness=0.5 · 6 Phase Offset=0` · out: `0 Color · 1 'Factor'(Fac)`.
- `RINGS` + `rings_direction='X'` puts the rings around the X axis, so the grain runs along X (verified visually: end-grain rings appear on the ±X faces).

**`ShaderNodeTexBrick`** ✓
- props: `offset=0.5, offset_frequency=2, squash=1.0, squash_frequency=2`.
- in: `0 Vector · 1 Color1 · 2 Color2 · 3 Mortar · 4 Scale=5 · 5 Mortar Size=0.02 · 6 Mortar Smooth=0.1 · 7 Bias=0 · 8 Brick Width=0.5 · 9 Row Height=0.25` · out: `0 Color · 1 'Factor'(Fac)`.
- No per-brick ID output. To get per-brick variation, use `Color1`/`Color2` + `Bias`, or rebuild bricks with Math nodes (floor of the row/column), as the weave does in §8.5.

**Other verified texture and utility nodes**
- `ShaderNodeTexWhiteNoise`: `noise_dimensions`; in `Vector, W`; out `Value, Color`. This is the per-cell / per-thread / per-hex **hash**.
- `ShaderNodeTexGradient`: `gradient_type ∈ {'LINEAR','QUADRATIC','EASING','DIAGONAL','SPHERICAL','QUADRATIC_SPHERE','RADIAL'}`.
- `ShaderNodeTexMagic`: `turbulence_depth`; in `Vector, Scale, Distortion`.
- `ShaderNodeTexChecker`: in `Vector, Color1, Color2, Scale`.
- `ShaderNodeRadialTiling` ✓ (new in 5.x): `normalize`; in `0 Vector (2D) · 1 Sides=5 · 2 Roundness=0`; out `Segment Coordinates, Segment ID, Segment Width, Segment Rotation`. Use it for rosettes, bolt circles and radial patterns.
- `ShaderNodeTexImage`: `projection ∈ {'FLAT','BOX','SPHERE','TUBE'}`, `projection_blend` (0..1), `interpolation ∈ {'Linear','Closest','Cubic','Smart'}`, `extension ∈ {'REPEAT','EXTEND','CLIP','MIRROR'}`.
- **`ShaderNodeHashValue` does not exist** in shader nodes (it is a Geometry Nodes node). Use White Noise as the hash.

### 1.2 Mix, Map Range and Math

**`ShaderNodeMix`** ✓ — props `data_type ∈ {'FLOAT','VECTOR','RGBA','ROTATION'}`, `factor_mode ∈ {'UNIFORM','NON_UNIFORM'}`, `blend_type` (19 modes: `MIX, DARKEN, MULTIPLY, BURN, LIGHTEN, SCREEN, DODGE, ADD, OVERLAY, SOFT_LIGHT, LINEAR_LIGHT, DIFFERENCE, EXCLUSION, SUBTRACT, DIVIDE, HUE, SATURATION, COLOR, VALUE`), `clamp_factor=True`, `clamp_result=False`.

| idx | name | identifier | type | enabled when |
|---|---|---|---|---|
| in 0 | Factor | `Factor_Float` | VALUE (**default 1.0**) | UNIFORM factor mode, any data_type |
| in 1 | Factor | `Factor_Vector` | VECTOR | `data_type='VECTOR'` + `factor_mode='NON_UNIFORM'` |
| in 2/3 | A/B | `A_Float`/`B_Float` | VALUE | FLOAT |
| in 4/5 | A/B | `A_Vector`/`B_Vector` | VECTOR | VECTOR |
| in 6/7 | A/B | `A_Color`/`B_Color` | RGBA | RGBA |
| in 8/9 | A/B | `A_Rotation`/`B_Rotation` | ROTATION | ROTATION |
| out 0..3 | Result | `Result_Float`/`_Vector`/`_Color`/`_Rotation` | | matching data_type |

Verified behaviors:
- `m.inputs['A']` returned `A_Float` while `data_type='FLOAT'` and `A_Color` after switching to `'RGBA'`. Name lookup picks the **available** socket, but **only if `data_type` is set before the lookup**.
- `m.inputs['A_Color']` → `KeyError`. `m.inputs.get('A_Color')` → `None`. Identifiers are *not* collection keys.
- Linking into a socket that was disabled at link time produces a link that is silently ignored. Always set `data_type`/`noise_type`/`feature` **before** you link.

Use this robust helper (identical to the one used to build every blueprint here):

```python
def S(sockets, key):
    """Identifier first ('A_Color', 'Result_Float', 'Orientation 2D'), then the first ENABLED socket with that name."""
    if isinstance(key, int):
        return sockets[key]
    for s in sockets:
        if s.identifier == key:
            return s
    for s in sockets:
        if s.name == key and s.enabled:
            return s
    return sockets[key]
```

`ShaderNodeMixRGB` ("Mix (Legacy)") still exists (`Fac, Color1, Color2`), but do not author new trees with it.

**`ShaderNodeMapRange`** ✓ — props `data_type ∈ {'FLOAT','FLOAT_VECTOR'}`, `interpolation_type ∈ {'LINEAR','STEPPED','SMOOTHSTEP','SMOOTHERSTEP'}`, `clamp=True`.
- FLOAT inputs: `0 Value=1 · 1 From Min · 2 From Max · 3 To Min · 4 To Max · 5 Steps` (Steps only with STEPPED). Outputs: `0 Result`.
- FLOAT_VECTOR inputs: `6 Vector · 7 From_Min_FLOAT3 · 8 From_Max_FLOAT3 · 9 To_Min_FLOAT3 · 10 To_Max_FLOAT3 · 11 Steps_FLOAT3`. Outputs: `1 Vector`. (The vector sockets share the display names "From Min" etc. **Use identifiers.**)
- Map Range is the workhorse of procedural layering: it turns noise into masks, sets roughness ranges, and thresholds edges (with SMOOTHSTEP).

**`ShaderNodeMath`** ✓ — 41 operations incl. `MULTIPLY_ADD, POWER, FLOOR, FRACT, FLOORED_MODULO, PINGPONG, SNAP, SMOOTH_MIN, SMOOTH_MAX, COMPARE, GREATER_THAN, ARCTAN2, WRAP`. Inputs are `Value`/`Value_001`/`Value_002`; **address them by index (0, 1, 2)**.

**`ShaderNodeVectorMath`** ✓ — 30 operations incl. `MULTIPLY_ADD, DOT_PRODUCT, CROSS_PRODUCT, PROJECT, REFLECT, REFRACT, FACEFORWARD, NORMALIZE, SCALE, FRACTION, MODULO, WRAP, SNAP`. Inputs `0 Vector · 1 Vector_001 · 2 Vector_002 · 3 Scale`. Outputs `0 Vector · 1 Value` (`Value` is enabled for `DOT_PRODUCT/LENGTH/DISTANCE`).

**Others:** `ShaderNodeValToRGB` (in `'Factor'` id `Fac`; out `Color, Alpha`); `ShaderNodeFloatCurve` (in `Factor, Value`); `ShaderNodeRGBCurve`; `ShaderNodeHueSaturation` (`Hue, Saturation, Value, Fac, Color`); `ShaderNodeBrightContrast` (in id `Bright`, name "Brightness"); `ShaderNodeSeparateColor`/`CombineColor` (`mode ∈ {'RGB','HSV','HSL'}`, sockets `Red, Green, Blue`); `ShaderNodeSeparateXYZ`/`CombineXYZ`; `ShaderNodeClamp` (`clamp_type ∈ {'MINMAX','RANGE'}`); `ShaderNodeVectorRotate` (`rotation_type ∈ {'AXIS_ANGLE','X_AXIS','Y_AXIS','Z_AXIS','EULER_XYZ'}`, `invert`; in `Vector, Center, Axis, Angle, Rotation`).

### 1.3 Coordinates and geometry

- `ShaderNodeTexCoord` ✓ out: `Generated, Normal, UV, Object, Camera, Window, Reflection`; props `object`, `from_instancer`.
- `ShaderNodeMapping` ✓ `vector_type ∈ {'POINT','TEXTURE','VECTOR','NORMAL'}`; in `Vector, Location, Rotation, Scale`.
- `ShaderNodeNewGeometry` ✓ (label "Geometry") out: `0 Position · 1 Normal · 2 Tangent · 3 True Normal · 4 Incoming · 5 Parametric · 6 Backfacing · 7 Pointiness · 8 Random Per Island`.
- `ShaderNodeObjectInfo` ✓ out: `Location, Color, Alpha, Object Index, Material Index, Random`. Use `Random` for per-object variation of instanced props.
- `ShaderNodeTangent` ✓ `direction_type ∈ {'RADIAL','UV_MAP'}`, `axis ∈ {'X','Y','Z'}`, `uv_map`.
- `ShaderNodeAttribute` ✓ `attribute_type ∈ {'GEOMETRY','OBJECT','INSTANCER','VIEW_LAYER','LIGHT'}`, `attribute_name`; out `Color, Vector, 'Factor'(Fac), Alpha`. This reads Geometry Nodes-baked curvature/edge masks.
- `ShaderNodeLayerWeight` (`Blend, Normal` → `Fresnel, Facing`) · `ShaderNodeFresnel` (`IOR, Normal` → `'Factor'(Fac)`).

### 1.4 Weathering inputs

- **`ShaderNodeAmbientOcclusion`** ✓ props: `samples=16` (1..128), `inside=False`, `only_local=False`. In: `0 Color · 1 Distance=1.0 · 2 Normal`. Out: `0 Color · 1 AO`.
  - `only_local=True` only tests the object against itself. This is the right setting for **cavity dirt**, because it ignores the floor and neighbouring objects.
  - `inside=True` measures how much material lies *behind* the surface (a thickness test). It is low on thin edges and convex corners, so it can serve as an alternative **edge mask** that also works on already-beveled meshes.
- **`ShaderNodeBevel`** ✓ props `samples=4` (2..128). In: `0 Radius=0.05 · 1 Normal`. Out: `0 Normal`. Cycles only.
- **`Geometry ▸ Pointiness`** ✓: Cycles only. It is computed per vertex, so it depends on mesh density (useless on an 8-vertex cube, good on sculpted or subdivided meshes).

### 1.5 Bump, Normal Map, Displacement

- **`ShaderNodeBump`** ✓ prop `invert`; in `0 Strength=1 · 1 Distance=0.001 · 2 Filter Width=0.1 · 3 Height=1 · 4 Normal`; out `Normal`.
  `Distance` is in **world/object units**, so keep it at 0.0003–0.02 m for realistic micro detail. `Filter Width` (new) controls the finite-difference footprint. Raise it to reduce aliasing from high-frequency noise.
  **Chaining:** feed `Bump.Normal` → the next `Bump.Normal` (or `NormalMap.Normal` → `Bump.Normal`) to layer meso on top of micro detail.
- **`ShaderNodeNormalMap`** ✓ `space ∈ {'TANGENT','OBJECT','WORLD','BLENDER_OBJECT','BLENDER_WORLD'}`, `uv_map`, **`convention ∈ {'OPENGL','DIRECTX'}`**, **`base ∈ {'ORIGINAL','DISPLACED'}`**; in `Strength, Color`; out `Normal`.
  Use `convention='DIRECTX'` for Unreal/Substance DX maps instead of inverting the green channel. The image must be `Non-Color`.
- **`ShaderNodeDisplacement`** ✓ `space ∈ {'OBJECT','WORLD'}`; in `0 Height=0 · 1 Midlevel=0.5 · 2 Scale=0.01 · 3 Normal`; out `Displacement` → `Material Output.Displacement` (input index 2).
  **Midlevel defaults to 0.5.** For procedural heights centred on 0, set `Midlevel=0`.
- **`ShaderNodeVectorDisplacement`** ✓ `space ∈ {'TANGENT','OBJECT','WORLD'}`; in `Vector, Midlevel=0, Scale`.
- **`ShaderNodeOutputMaterial`** ✓ `target ∈ {'ALL','EEVEE','CYCLES'}`; in `Surface, Volume, Displacement, Thickness`.
- **Material** ✓: `displacement_method ∈ {'BUMP','DISPLACEMENT','BOTH'}`, `max_vertex_displacement` (EEVEE bound), `surface_render_method ∈ {'DITHERED','BLENDED'}`, `thickness_mode ∈ {'SPHERE','SLAB'}`, `blend_method` (legacy). `mat.cycles`: `use_bump_map_correction`, `emission_sampling`, `volume_*`.
- **Subdivision for true displacement** ✓: `SubsurfModifier.use_adaptive_subdivision`, `adaptive_space ∈ {'PIXEL','OBJECT'}`, `adaptive_pixel_size=1.0`, `adaptive_object_edge_length=0.01`. Scene: `scene.cycles.dicing_rate`, `preview_dicing_rate`, `max_subdivisions`, `dicing_camera`, `offscreen_dicing_scale`. **There is no `feature_set='EXPERIMENTAL'` toggle anymore.**
  Verified by render: a UV sphere with `use_adaptive_subdivision=True, adaptive_space='PIXEL'` + `displacement_method='BOTH'` showed true silhouette displacement in Cycles (contact sheet, row 3, first object).

### 1.6 Principled BSDF socket map (5.3.1, for wiring patterns)
`0 Base Color · 1 Metallic · 2 Roughness · 3 IOR · 4 Alpha · 5 Thin Wall (BOOLEAN, new) · 6 Normal · 7 Weight (disabled) · 8 Diffuse Roughness · 9 Subsurface Weight · 10 Subsurface Radius · 11 Subsurface Scale · 12 Subsurface IOR · 13 Subsurface Anisotropy · 14 Specular IOR Level · 15 Specular Tint · 16 Anisotropic · 17 Anisotropic Rotation · 18 Tangent · 19 Transmission Weight · 20 Transmission Dispersion Scale · 21 Transmission Dispersion Abbe Number · 22 Coat Weight · 23 Coat Roughness · 24 Coat IOR · 25 Coat Tint · 26 Coat Normal · 27 Sheen Weight · 28 Sheen Roughness · 29 Sheen Tint · 30 Emission Color · 31 Emission Strength · 32 Thin Film Thickness · 33 Thin Film IOR` · props `distribution ∈ {'GGX','MULTI_GGX'}`, `subsurface_method ∈ {'BURLEY','RANDOM_WALK','RANDOM_WALK_SKIN','RANDOM_WALK_LEGACY'}`.
Note that `Transmission Dispersion *` and `Thin Wall` are newer than many tutorials. Wire everything by name; never by index across versions.

---

## 2. Multi-scale layering: the craft model

Real surfaces carry information at **three spatial bands at once**. Procedural materials that read as "CG plastic" nearly always have just one band (a single noise at a single scale) or put all bands into Base Color only. The rule for `textures.py`:

| Band | Real-world size | Drives | Typical nodes |
|---|---|---|---|
| **Macro** (breakup) | 0.3–5 m | albedo hue/value drift (±5–15 %), roughness drift (±0.05–0.15), wetness and dirt zones | Noise FBM scale 0.3–3, detail 2–5; Gradient; Object Info Random |
| **Meso** (structure) | 5 mm–30 cm | the *identity* of the material: strata, rings, pits, aggregate, weave, scratches, paint chips | Wave, Voronoi (F1/edge/Detail), Ridged/Hetero Noise, Gabor, Brick, Math lattices |
| **Micro** (grain) | 0.05–5 mm | specular breakup: roughness micro-variation and bump only; rarely albedo | high-scale Noise (100–1000 /m), Gabor streaks, Voronoi speckle |

Rules that the blueprints apply:
1. **Every band feeds Roughness**, not only Base Color. Roughness variation is what reads as "real" under a key light. (Bakes in §9 show measured roughness std 0.02–0.10 per pattern, with no flat roughness anywhere.)
2. **Albedo stays inside physical bounds** (≈0.03–0.85 linear for dielectrics). Author colours in sRGB and convert with a `lin()` helper.
3. **Height is a sum of bands** with decreasing weights, fed to chained Bump nodes: micro bump first (small Distance), then meso bump with `Normal` = micro output.
4. **Masks are reused.** One puddle or wear mask drives albedo (darken), roughness (smooth), bump strength (flatten) and metallic (expose). Consistency across channels is what sells weathering.
5. **Coordinates:** use **Object** coordinates by default. They are UV-independent, keep a metric scale for unit-scale objects, and need no triplanar projection for 3D procedurals. Apply object scale (or multiply in `Mapping.Scale`) so texture density matches the world. Use UV only for patterns that must follow the surface topology (fabric on garments, labels).
6. **Anti-aliasing:** micro bands at 300–1000 /m alias at a distance. Keep `Bump.Filter Width ≥ 0.1`, cap Noise `Detail` at 6–8 for micro bands, and rely on Cycles AA. For EEVEE, bake (§9).

---

## 3. Musgrave → Noise migration (4.1+ / 5.x)

✓ `ShaderNodeTexMusgrave` is gone in 5.3.1. Blender 4.1 merged it into the Noise Texture node. Mapping:

| Old Musgrave `musgrave_type` | New `ShaderNodeTexNoise.noise_type` | Extra sockets |
|---|---|---|
| `FBM` | `'FBM'` | — |
| `MULTIFRACTAL` | `'MULTIFRACTAL'` | — |
| `RIDGED_MULTIFRACTAL` | `'RIDGED_MULTIFRACTAL'` | Offset, Gain |
| `HYBRID_MULTIFRACTAL` | `'HYBRID_MULTIFRACTAL'` | Offset, Gain |
| `HETERO_TERRAIN` | `'HETERO_TERRAIN'` | Offset |

? INFERRED (Blender 4.1 release notes, not re-derived here): the old Musgrave `Dimension` maps to Noise `Roughness` via `Roughness = Lacunarity^(−Dimension)`, and old `Detail` maps to `Detail − 1`. Old Musgrave had no distortion; Noise adds `Distortion` (0 = off). Set `normalize=False` for raw Musgrave-like amplitude. Normalisation applies only to FBM; the other types always need Map Range.

Compatibility helper for `_compat.py`:

```python
def musgrave(g, vec, kind="FBM", scale=5.0, detail=2.0, dimension=2.0, lacunarity=2.0, offset=0.0, gain=1.0):
    n = g.nodes.new("ShaderNodeTexNoise")
    n.noise_type = kind                      # set BEFORE linking (enables Offset/Gain)
    n.normalize = False
    n.inputs["Scale"].default_value = scale
    n.inputs["Detail"].default_value = max(detail - 1.0, 0.0)
    n.inputs["Roughness"].default_value = lacunarity ** (-dimension)
    n.inputs["Lacunarity"].default_value = lacunarity
    if kind in ("RIDGED_MULTIFRACTAL", "HYBRID_MULTIFRACTAL", "HETERO_TERRAIN"):
        n.inputs["Offset"].default_value = offset
    if kind in ("RIDGED_MULTIFRACTAL", "HYBRID_MULTIFRACTAL"):
        n.inputs["Gain"].default_value = gain
    return n
```

**Which noise type for what:**
- `FBM`: general breakup (macro albedo and roughness).
- `RIDGED_MULTIFRACTAL`: sharp crests → **crack lines, erosion ridges, veins in marble, scratch networks**. Threshold the top of the range.
- `HETERO_TERRAIN` / `HYBRID_MULTIFRACTAL`: smooth lowlands with rough highs → **weathering that collects in some zones only**, uneven rust and lichen distribution.
- `MULTIFRACTAL`: high-contrast, spiky distribution. Use it for **speckle density** and **sparse grime**.
- **Gabor** (4.3+): anything with a **dominant direction**. Use stretched FBM as the fallback on 4.2.

---

## 4. Triplanar / box projection

- **Image textures:** `ShaderNodeTexImage.projection='BOX'` + `projection_blend` 0.1–0.3 + **Object** (or Generated) coordinates in the Vector socket. ✓ The props exist with `projection_blend` hard range 0..1. Box projection uses object-space normals, so it is stable under deformation-free animation. Use it for walls, rocks and assets without good UVs.
- **Procedural textures:** a 3D noise evaluated at Object coordinates is *already* seamless on every face. Triplanar projection is unnecessary and only blurs the texture. Use triplanar logic only for **2D-only** patterns (Gabor 2D, Brick, weave, images).
- **Normal maps with box projection:** BOX-projected tangent-space normal maps are not reoriented per face. For hero assets, either bake to UVs (§9) or do triplanar in nodes. In node-based triplanar, sample three planar projections (`YZ`, `XZ`, `XY` from Separate XYZ) and weight them by `|N|^k / Σ` with Geometry Normal in object space. Swizzle the decoded normals per axis (Ben Golus' "whiteout"/RNM triplanar). This takes ~40 nodes; prefer baking.

---

## 5. Weathering masks (cavity, edges, curvature)

### 5.1 Cavity / crevice dirt
`AO(only_local=True, Distance = 0.05–0.15 m, samples 8–16).AO → Map Range(0.4…1.0 → 1…0)` = cavity mask (1 in crevices). Use it to darken albedo by 30–60 %, add roughness (+0.05–0.15) and multiply by a grime noise so the mask is not uniform. Verified in the `weathered_stone` blueprint.

### 5.2 Edge wear (convex edges)
Three sources, ranked:

| Source | Engine | Strength | Weakness (measured, §10.2) |
|---|---|---|---|
| `1 − dot(Bevel(r).Normal, Geometry.Normal)` | **Cycles only** | Crisp; radius in metres; independent of topology density | **Needs hard edges**: **0.000** on a smooth-shaded cube and ≤0.026 on a cube with a Bevel modifier. Max 0.088/0.165/0.285 for r = 0.01/0.02/0.05 on a hard 90° edge (theory: 1−cos45° = 0.293) |
| `1 − AO(inside=True, only_local=True, Distance≈2r)` | **Cycles + EEVEE** (similar distributions: p90 0.131 vs 0.150) | Works on pre-beveled and smooth meshes; also catches thin parts | Noisier; also fires on thin plates; needs 16+ samples |
| `Geometry.Pointiness` | **Cycles only** (EEVEE: constant 0.5) | Free | Per-vertex: a constant 0.696 on an 8-vertex cube, and only 0.50–0.63 on a 3× simple-subdivided cube. Needs dense, sculpted topology |
| Geometry Nodes `Edge Angle`/curvature stored as an attribute → `ShaderNodeAttribute` | **Any (EEVEE too)** | Engine independent, exportable | Needs a GN modifier and enough topology |

Breakup: multiply the edge mask by a remapped, high-detail noise (`Detail 8–12`, `Roughness 0.65–0.75`). Then threshold with **Map Range SMOOTHSTEP** over a narrow window (≈0.05–0.1). Real chips have crisp boundaries; soft gradients read as airbrushed. Drive **albedo + metallic + roughness + a bump step** (`Height = 1 − wear`) from the same mask.

### 5.3 Curvature calibration (measured)
Map `1 − dot(Bevel, N)` with `From Max ≈ 0.12` (r = 0.02). Map `1 − AO_inside` with `From 0.05..0.35` (Distance = 2r). Take the `MAXIMUM` of the two. The numbers come from §10.2.

### 5.4 EEVEE behaviour (measured)
Bevel → 0 and Pointiness → 0.5 constant in EEVEE. AO (including `inside=True`) works in EEVEE with values close to Cycles (§10.3).
**`textures.py` should warn when `scene.render.engine != 'CYCLES'` and the graph uses Bevel or Pointiness.** It should fall back to `mode='INSIDE'` or offer `bake_procedural_pbr`.

---

## 6. Hex-tiling (anti-repetition for image textures) — verified node group

**Algorithm** (Heitz & Neyret 2018, "High-Performance By-Example Noise using a Histogram-Preserving Blending Operator"; Mikkelsen 2022, "Practical Real-Time Hex-Tiling", JCGT 11(3)):
1. Scale the UV by `2·√3·HexScale` and skew it into a triangle lattice: `sx = x − y/√3`, `sy = 2y/√3`.
2. `b = floor(s)`, `f = s − b`, `fz = 1 − fx − fy`. The sign `S = (fz > 0)` picks the upper or lower triangle.
3. Vertices: `v1 = b + (1−S)(1,1)`, `v2 = b + (1−S, S)`, `v3 = b + (S, 1−S)`. Barycentric weights: `w1 = |fz|`, `w2 = |(1−S) − fy|`, `w3 = |(1−S) − fx|`. (The branch-free form was derived here and verified, §10.1.)
4. Per vertex, hash `(vx, vy, seed)` with **White Noise 3D → Color**. The R/G channels give a random offset and B gives a random rotation angle `2π·B·Rotation`.
5. Sample the texture three times at `UVi = RotZ(uv, angle_i) + offset_i`.
6. Blend with contrast-sharpened, renormalised weights: `wi' = wi^Contrast / Σ wj^Contrast`. A Contrast of 3–6 reduces the washed-out "ghosting" of linear blending (Mikkelsen's approximate variance preservation).

**Group interface (`Blendy_HexTile`, `ShaderNodeTree`)** — built with the 5.x `ng.interface.new_socket(name, in_out=…, socket_type=…)` API ✓:
- Inputs: `Vector` (Vector), `Hex Scale` (1.0), `Rotation` (0..1, 1.0), `Offset` (1.0), `Contrast` (4.0), `Seed` (0.0)
- Outputs: `UV1, UV2, UV3` (Vector), `W1, W2, W3` (Float), `Angle1, Angle2, Angle3` (Float, radians)

The group returns coordinates and weights, **not** colours. A node group cannot sample an `Image` passed in as a parameter, and returning coordinates lets the same group drive *any* sampler (image, procedural lattice, or a whole sub-graph). The caller instantiates 3 samplers and sums `Ci·Wi` with `VectorMath SCALE` + `ADD`. (Mikkelsen's paper also samples three times.)

**Normal maps with hex tiling:** with `Rotation > 0`, decoded tangent XY must be **rotated by `Angle_i`** before blending, or lighting will point in random directions. Alternatively, set `Rotation = 0` for normal maps and for strongly directional textures (wood, brushed metal, fabric). Weighted-sum the decoded normals, then renormalise.

**Builder code (verified):**

```python
import math, bpy

def build_hex_tiling_group(name="Blendy_HexTile"):
    if name in bpy.data.node_groups:
        return bpy.data.node_groups[name]
    ng = bpy.data.node_groups.new(name, "ShaderNodeTree")
    itf = ng.interface
    itf.new_socket("Vector", in_out="INPUT", socket_type="NodeSocketVector")
    for nm, dv in (("Hex Scale", 1.0), ("Rotation", 1.0), ("Offset", 1.0), ("Contrast", 4.0), ("Seed", 0.0)):
        itf.new_socket(nm, in_out="INPUT", socket_type="NodeSocketFloat").default_value = dv
    for pre, st in (("UV", "NodeSocketVector"), ("W", "NodeSocketFloat"), ("Angle", "NodeSocketFloat")):
        for i in (1, 2, 3):
            itf.new_socket(f"{pre}{i}", in_out="OUTPUT", socket_type=st)
    N, L = ng.nodes, ng.links
    gi, go = N.new("NodeGroupInput"), N.new("NodeGroupOutput")

    def math_(op, a, b=None, c=None):
        n = N.new("ShaderNodeMath"); n.operation = op
        for i, v in enumerate((a, b, c)):
            if v is None: continue
            (L.new(v, n.inputs[i]) if isinstance(v, bpy.types.NodeSocket) else setattr(n.inputs[i], "default_value", v))
        return n.outputs[0]

    def vec(op, a, b=None, scale=None):
        n = N.new("ShaderNodeVectorMath"); n.operation = op
        for i, v in enumerate((a, b)):
            if v is None: continue
            (L.new(v, n.inputs[i]) if isinstance(v, bpy.types.NodeSocket) else setattr(n.inputs[i], "default_value", v))
        if scale is not None:
            (L.new(scale, n.inputs[3]) if isinstance(scale, bpy.types.NodeSocket) else setattr(n.inputs[3], "default_value", scale))
        return n.outputs[0]

    V = gi.outputs["Vector"]
    hv = vec("SCALE", V, scale=math_("MULTIPLY", gi.outputs["Hex Scale"], 2.0 * math.sqrt(3.0)))
    sep = N.new("ShaderNodeSeparateXYZ"); L.new(hv, sep.inputs[0])
    x, y = sep.outputs["X"], sep.outputs["Y"]
    sx = math_("MULTIPLY_ADD", y, -0.57735027, x)       # x - y/sqrt(3)
    sy = math_("MULTIPLY", y, 1.15470054)               # 2y/sqrt(3)
    bx, by = math_("FLOOR", sx), math_("FLOOR", sy)
    fx, fy = math_("SUBTRACT", sx, bx), math_("SUBTRACT", sy, by)
    fz = math_("SUBTRACT", math_("SUBTRACT", 1.0, fx), fy)
    s = math_("GREATER_THAN", fz, 0.0)
    ns = math_("SUBTRACT", 1.0, s)
    w = [math_("ABSOLUTE", fz), math_("ABSOLUTE", math_("SUBTRACT", ns, fy)), math_("ABSOLUTE", math_("SUBTRACT", ns, fx))]
    verts = [(math_("ADD", bx, ns), math_("ADD", by, ns)),
             (math_("ADD", bx, ns), math_("ADD", by, s)),
             (math_("ADD", bx, s),  math_("ADD", by, ns))]
    wp = [math_("POWER", wi, gi.outputs["Contrast"]) for wi in w]
    tot = math_("MAXIMUM", math_("ADD", math_("ADD", wp[0], wp[1]), wp[2]), 1e-6)
    for i, (vx, vy) in enumerate(verts, 1):
        cxyz = N.new("ShaderNodeCombineXYZ")
        L.new(vx, cxyz.inputs["X"]); L.new(vy, cxyz.inputs["Y"]); L.new(gi.outputs["Seed"], cxyz.inputs["Z"])
        wn = N.new("ShaderNodeTexWhiteNoise"); wn.noise_dimensions = "3D"
        L.new(cxyz.outputs[0], wn.inputs["Vector"])
        sc = N.new("ShaderNodeSeparateColor"); L.new(wn.outputs["Color"], sc.inputs["Color"])
        ang = math_("MULTIPLY", math_("MULTIPLY", sc.outputs["Blue"], 2.0 * math.pi), gi.outputs["Rotation"])
        rot = N.new("ShaderNodeVectorRotate"); rot.rotation_type = "Z_AXIS"
        L.new(V, rot.inputs["Vector"]); L.new(ang, rot.inputs["Angle"])
        off = vec("SCALE", vec("MULTIPLY", wn.outputs["Color"], (1.0, 1.0, 0.0)),
                  scale=math_("MULTIPLY", gi.outputs["Offset"], 8.0))
        L.new(vec("ADD", rot.outputs["Vector"], off), go.inputs[f"UV{i}"])
        L.new(math_("DIVIDE", wp[i - 1], tot), go.inputs[f"W{i}"])
        L.new(ang, go.inputs[f"Angle{i}"])
    return ng
```

Usage: `grp = nodes.new("ShaderNodeGroup"); grp.node_tree = build_hex_tiling_group()`. Then, for i in 1..3: an Image Texture with `Vector ← grp.outputs[f"UV{i}"]`, `VectorMath SCALE(Color, W_i)`, and `ADD` → Base Color. Use **Non-Color** images for roughness and normals. Cost: 3× texture samples + ~60 math nodes. That is fine in Cycles, but bake it for EEVEE-heavy scenes.

Measured results are in §10.1: the weights sum to exactly 1.0 everywhere, and the render shows the repetition broken.

---

## 7. Reoriented Normal Mapping (RNM) — verified node group

When two **tangent-space normal maps** are combined (base + detail, or hex-tiled detail over a UV base), naive "overlay"/"linear-light" blending flattens both. RNM (Barré-Brisebois & Hill, 2012, "Blending in Detail") rotates the detail normal onto the base normal:

```
t = base·(2,2,2) + (−1,−1,0)
u = detail·(−2,−2,2) + (1,1,−1)
r = normalize(t·dot(t,u) − u·t.z)
out = r·0.5 + 0.5                      # re-encode → ShaderNodeNormalMap.Color (Non-Color)
```

Node group `Blendy_RNM` (Color inputs `Base`, `Detail`; Color output): `VectorMath MULTIPLY_ADD(Base, (2,2,2), (−1,−1,0))`, `MULTIPLY_ADD(Detail, (−2,−2,2), (1,1,−1))`, `DOT_PRODUCT`, `SCALE` ×2, `SUBTRACT`, `NORMALIZE`, `MULTIPLY_ADD(·, 0.5, 0.5)`.
✓ Numeric verification (EMIT bake of the group with constant inputs `Base=(0.62,0.45,0.93)`, `Detail=(0.40,0.58,0.95)`): **baked `(0.5144, 0.5396, 0.9982)` = Python reference `(0.5144, 0.5396, 0.9982)`**.

**When to use which in Blender:**
- Two image normal maps in the same tangent space → **RNM group** → one Normal Map node.
- Image normal map + procedural height → `NormalMap.Normal → Bump.Normal` (**Bump chaining**). Blender does the reorientation in shading space, so no RNM is needed.
- Two procedural heights → **add the heights** (weighted) into one Bump, or chain Bumps with different Distances (micro first).

---

## 8. Verified blueprints for `textures.py`

All nine blueprints below were built with the helper class from §1.2 (`G.node/.m/.vm/.maprange/.mix/.noise/.voronoi/.bump/.ramp`) and **rendered without errors in Cycles in 5.3.1** (§10). Coordinates are **Object** space through a Mapping node unless stated. Scales assume a ~1 m object. Colours are linear (authored as sRGB and passed through `lin()`).

Notation: `MR(x, a,b → c,d)` = Map Range; `N(scale, detail, rough, type)` = Noise; `V(scale, feature)` = Voronoi.

### 8.1 `brushed_metal`
| Band | Graph |
|---|---|
| micro | **Gabor 2D** `Scale 60, Frequency 12, Anisotropy 1, Orientation 2D 0` → `MR(Value, −0.6,0.6 → 0,1)` = streak |
| meso | `N(1, 6, 0.6)` on `Vector × (2, 220, 220)` = stretched streak noise (also the 4.0–4.2 fallback for Gabor) |
| macro | `N(2.5, 4, 0.55)` → `MR(0.35,0.7)` = smudge/tarnish |
| Roughness | `MR(0.6·streak + 0.4·meso → 0.16..0.32) + 0.12·smudge` |
| Base Color | `Mix RGBA(0.35·smudge, steel (0.56,0.57,0.58), tarnish lin(0.52,0.48,0.42))`; Metallic 1 |
| Anisotropy | `Anisotropic 0.65`, `Tangent ← ShaderNodeTangent(direction_type='RADIAL', axis='X')` so the grooves run along X. Use `axis='Z'` for **circular** brushing (lids, knobs), or `'UV_MAP'` for UV-aligned brushing |
| Normal | `Bump(0.7·streak + 0.3·meso, Strength 0.08, Distance 0.0005)` |

### 8.2 `ceramic_glaze`
| Band | Graph |
|---|---|
| macro | `N(2, 3, 0.5)` → glaze pooling: `Mix RGBA(MR(→0..0.6), glaze, glaze×0.55)`; roughness `MR(→0.06..0.16)`; coat roughness `MR(→0.02..0.06)` |
| meso | speckles: `V(180, F1).Distance → MR(0..0.09 → 1..0)` × `(Separate(V.Color).Red > 0.82)` → speckle colour lin(0.08,0.07,0.06); speckles raise roughness by +0.35 |
| micro | orange peel: `N(90, 2, 0.4)` → `Bump(Strength 0.04, Distance 0.001)` → **`Coat Normal`** (the peel lives in the glaze layer) |
| BSDF | `Coat Weight 1, Coat IOR 1.52`; base `Normal ← Bump(speckle, 0.25, 0.0005)` |

### 8.3 `weathered_stone`
| Band | Graph |
|---|---|
| macro | warp `N(0.8,3).Color` → `Vector + 0.35·warp` → **Wave BANDS Z** `Scale 1.6, Distortion 4, Detail 4, Detail Scale 1.5` = strata; patches `N(1.2, 5, 0.6)`; ColorRamp `(0.25 dark, 0.5 base, 0.75 light)` on `0.5·strata + 0.5·patch` |
| meso | cracks: **`N(3, 6, 0.55, RIDGED_MULTIFRACTAL, normalize=False, Offset 1, Gain 2)`** → `MR(0.75..1.0)`; pits: `V(22, F1).Distance → MR(0..0.18 → 1..0, SMOOTHSTEP)` × `(V.Color.R > 0.6)` |
| micro | grain `N(260, 8, 0.7)` → overlay into albedo at 0.25, micro bump |
| cavity | `AO(only_local, Distance 0.08)` → `MR(0.4..1 → 1..0)`; `dirt = max(cavity, 0.8·pits, 0.7·cracks)` darkens albedo toward lin(0.12,0.10,0.08) |
| Roughness | `MR(patch → 0.62..0.88) + 0.1·dirt` (clamped) |
| Height/Normal | `h = 0.3·strata + 0.15·grain − 0.6·pits − 0.5·cracks`; `Bump(grain, 0.25, 0.002)` → chained into `Bump(h, 0.6, 0.02)` |
| Displacement variant | `mat.displacement_method='BOTH'`, `Displacement(Height h, Midlevel 0, Scale 0.04, space OBJECT)` → Output.Displacement + adaptive Subsurf (verified, §1.5) |

### 8.4 `wood_grain`
| Band | Graph |
|---|---|
| meso (rings) | distortion `N(1, 3)` on `Vector × (0.25, 1.5, 1.5)` → `Vector + 0.25·(Color − 0.5)` → **Wave RINGS, rings_direction 'X', profile SAW**, `Scale 6, Distortion 1.5, Detail 3, Detail Scale 2` → `POWER 2.2` (sharp latewood edge). ✓ The measured Wave period is **π/(10·Scale) m** (BANDS: 0.314 m at Scale 1, 0.0628 m at Scale 5). Scale 6 gives 52 mm stylised rings; real growth rings at 3–10 mm need Scale 30–100 |
| micro (fibre) | `N(1, 6, 0.6)` on `Vector × (1.5, 90, 90)` (stretched along the grain) |
| pores | `N(1, 1)` on `Vector × (6, 160, 160)` → `MR(0.62..0.70)` = elongated pore ticks → negative bump |
| macro | `N(0.7, 2)` → `Mix MULTIPLY` darkening up to 25 % |
| colour | ColorRamp `(0.15 earlywood lin(0.62,0.42,0.25), 0.75 latewood lin(0.32,0.18,0.09))` on `0.8·ring + 0.25·fibre` |
| Roughness | varnished: `MR(→0.35..0.55)` + `Coat Weight 0.8`, `Coat Roughness MR(macro → 0.04..0.12)`; raw: `MR(→0.62..0.82)` and no coat |
| Normal | `Bump(0.3·ring − pores, 0.2, 0.0015)` |
| Tip | For hex-tiled *photo* wood, set `Rotation=0` (keep the grain direction). Randomise `Offset` and use `Object Info ▸ Random` as `Seed` for per-plank variation. |

### 8.5 `woven_fabric` (plain weave, Math lattice — deterministic)
| Step | Graph |
|---|---|
| lattice | `u = X·T, w = Y·T` (T = threads/m, 160 default); `fu, fw = FRACT`; `cu, cw = FLOOR`; `parity = FLOORED_MODULO(cu + cw, 2)` |
| thread profile | cross-sections `sin(π·fu)` (warp) and `sin(π·fw)` (weft), each multiplied by the other axis's `sin(π·f)` so the over-thread dives at its cell ends; `height = Mix FLOAT(Factor=parity, A=warp, B=weft)` |
| fibre | `N(1, 4)` on `Vector × (T/2, 8T, 40)` and `× (8T, T/2, 40)`, chosen by parity = fibres run along each thread |
| per-thread dye | `WhiteNoise 1D(W = Mix(parity, cu, cw)).Value → MR(→0.85..1.1)` |
| colour | `dye × macro MR(N(1.5,3) → 0.9..1.05) × MR(height → 0.65..1.0)` × base |
| BSDF | `Roughness MR(fibre → 0.78..0.95)`, **`Sheen Weight 0.8, Sheen Roughness 0.45, Sheen Tint (1,0.92,0.9)`**, `Bump(height + 0.25·fibre, 0.6, 0.0008)` |
| Notes | Use **UV** coordinates on garments (the weave must follow the cloth). At T = 160/m the weave is sub-pixel beyond ~1.5 m, so check close-ups (§10). For twill, use `parity = FLOORED_MODULO(cu + cw·k, n)` with the comparison `< n/2`. |

### 8.6 `wet_asphalt`
| Band | Graph |
|---|---|
| meso aggregate | `V(120, F1)`: `Color.R` → stone tone `Mix(lin(0.09)…lin(0.20,0.19,0.18))`; `Distance → MR(0.38..0.52)` = binder gaps → bitumen lin(0.035) (lower thresholds such as 0.25 give sparse "white dots") |
| micro | `N(450, 6, 0.65)` → dry roughness `MR(→0.80..0.92)` and bump |
| macro puddles | `pn = N(0.5, 4, 0.55)`; `lo = 1 − coverage`; `wet = MR(pn, lo−0.03..lo+0.03, SMOOTHSTEP)`; `damp = MR(pn, lo−0.12..lo, SMOOTHSTEP)` |
| channels | albedo × (1 − 0.55·max(wet,damp)) (wet darkening); roughness `Mix(damp, dry, 0.35)` → `Mix(wet, ·, 0.04)` = **0.04–0.92 span**; **bump strength = 0.5·(1 − wet)** (standing water flattens the normal) |
| Tip | For rain, add `Coat Weight = wet` with `Coat Roughness 0.02` and `Coat IOR 1.33`, so the water layer sits *on* the asphalt instead of replacing its roughness. |

### 8.7 `frosted_glass`
| | |
|---|---|
| BSDF | `Transmission Weight 1, IOR 1.5, Base Color (0.92,0.95,0.95)`; **`Thin Wall` True for single-face panes** (new boolean socket) |
| macro | smudge `N(3, 4, 0.55)` → `Roughness MR(→0.22..0.42)` (finger-mark variation, never a single roughness value) |
| micro | sand-blast `N(900, 4, 0.7)` → `Bump(0.08, 0.0003)` |
| Optional | `Transmission Dispersion Scale 0.02–0.05` (Abbe ~50 for crown glass) for subtle colour fringing |

### 8.8 `hex_tiling` — see §6 (group + 3-sample blend).

### 8.9 `edge_wear` (`build_edge_wear_mask` + painted-metal demo)

```python
def build_edge_wear_mask(g, bevel_radius=0.015, ao_distance=0.15, noise_scale=8.0, strength=0.6, mode="BOTH"):
    """Returns (wear, cavity) float sockets.
    mode 'BEVEL' : 1-dot(Bevel.Normal, N)  Cycles only; needs HARD edges (≈0 on smooth/pre-beveled meshes)
         'INSIDE': 1-AO(inside=True)       Cycles + EEVEE; works on pre-beveled meshes
         'BOTH'  : max of the two (default)"""
    geo = g.node("ShaderNodeNewGeometry")
    parts = []
    if mode in ("BEVEL", "BOTH"):
        bev = g.node("ShaderNodeBevel", samples=8, inputs={"Radius": bevel_radius})
        d = g.vm("DOT_PRODUCT", bev.outputs["Normal"], S(geo.outputs, "Normal"))
        parts.append(g.maprange(g.m("SUBTRACT", 1.0, d), 0.0, 0.12))       # hard 90° edge: max .088/.165/.285 @ r=.01/.02/.05
    if mode in ("INSIDE", "BOTH"):
        aoi = g.node("ShaderNodeAmbientOcclusion", samples=16, inside=True, only_local=True,
                     inputs={"Distance": max(bevel_radius * 2.0, 0.01)})
        parts.append(g.maprange(g.m("SUBTRACT", 1.0, S(aoi.outputs, "AO")), 0.05, 0.35))
    edge = parts[0] if len(parts) == 1 else g.m("MAXIMUM", parts[0], parts[1])
    nz = g.noise(S(g.node("ShaderNodeTexCoord").outputs, "Object"), noise_scale, detail=10, rough=0.7).outputs["Fac"]
    score = g.m("MULTIPLY", edge, g.maprange(nz, 0.35, 0.65, 0.0, 2.0))  # noise breakup → chips, not a uniform band
    thr = 1.0 - strength * 0.8
    wear = g.maprange(score, thr, thr + 0.08, 0.0, 1.0, interp="SMOOTHSTEP")   # crisp chip boundary
    ao = g.node("ShaderNodeAmbientOcclusion", samples=16, only_local=True, inputs={"Distance": ao_distance})
    cavity = g.maprange(S(ao.outputs, "AO"), 0.5, 1.0, 1.0, 0.0)
    return wear, cavity
```
The painted-metal demo uses one `wear` mask to drive Base Color (paint lin(0.55,0.12,0.07) → steel 0.55), Metallic (0 → 1), Roughness (0.42 → 0.22) and `Bump(1 − wear, 0.4, 0.0004)` (paint-chip step). `cavity × 0.7` darkens toward grime lin(0.08,0.06,0.05).

---

## 9. Headless Cycles PBR baking (`bake_procedural_pbr`)

Verified API ✓:
- `bpy.ops.object.bake(type, pass_filter, filepath, width, height, margin, margin_type, use_selected_to_active, max_ray_distance, cage_extrusion, cage_object, normal_space, normal_r, normal_g, normal_b, target, save_mode, use_clear, use_cage, use_split_materials, use_automatic_name, uv_layer)`
- `type ∈ {'COMBINED','AO','SHADOW','POSITION','NORMAL','UV','ROUGHNESS','EMIT','ENVIRONMENT','DIFFUSE','GLOSSY','TRANSMISSION'}`; `pass_filter ⊂ {'NONE','EMIT','DIRECT','INDIRECT','COLOR','DIFFUSE','GLOSSY','TRANSMISSION'}`
- `scene.render.bake`: `margin=16`, `margin_type ∈ {'ADJACENT_FACES','EXTEND'}`, `normal_space ∈ {'OBJECT','TANGENT'}`, `target ∈ {'IMAGE_TEXTURES','VERTEX_COLORS'}`, `use_selected_to_active`, `cage_extrusion`, `max_ray_distance`, `use_pass_direct/indirect/color`.
- The engine must be `CYCLES`. Bake samples = `scene.cycles.samples`.

Recipe (works with `--background --factory-startup`, no context override needed):
```python
scene.render.engine = "CYCLES"; scene.cycles.samples = 16; scene.cycles.use_denoising = False
bpy.context.view_layer.objects.active = ob; ob.select_set(True)
for btype, colorspace, kw in (("DIFFUSE", "sRGB", {"pass_filter": {"COLOR"}}),
                              ("ROUGHNESS", "Non-Color", {}),
                              ("NORMAL", "Non-Color", {"normal_space": "TANGENT"}),
                              ("AO", "Non-Color", {})):
    img = bpy.data.images.new(f"{ob.name}_{btype}", res, res, float_buffer=(btype == "NORMAL"))
    img.colorspace_settings.name = colorspace
    tn = mat.node_tree.nodes.new("ShaderNodeTexImage"); tn.image = img
    mat.node_tree.nodes.active = tn                      # bake target = ACTIVE image node in EACH material
    bpy.ops.object.bake(type=btype, margin=4, use_clear=True, **kw)
    img.filepath_raw = f"{out}/{ob.name}_{btype}.png"; img.file_format = "PNG"; img.save()
    mat.node_tree.nodes.remove(tn)                       # never leave the bake node behind
```

Gotchas (verified unless marked):
- ✓ **Metals bake black for `DIFFUSE`/`COLOR`.** In our run, `BP_brushed_metal_DIFFUSE` came out as a constant image. Fix: temporarily link `Base Color` source → `Emission.Color` → Output.Surface, bake `EMIT`, then restore the links. The same trick works for `METALLIC` (no native pass) and for any custom mask (wear, cavity).
- ✓ The object must have a UV map (primitives do). For generated meshes, call `uv_inspect`/`smart_project` first.
- ✓ **Normal → 16/32-bit float EXR** (`float_buffer=True`, `file_format='OPEN_EXR'`). 8-bit PNG bands on smooth gradients.
- ✓ `AO` on an isolated object bakes white unless other geometry occludes it. Bake AO with the neighbours visible, or treat it as cavity-only.
- ? Baking `NORMAL` captures Bump/Normal Map node output but **not** material Displacement. Bake displacement height via EMIT of the height socket.
- ? `ROUGHNESS` bakes the BSDF roughness input. Coat roughness needs an EMIT bake.

---

## 10. Empirical results (Blender 5.3.1, Apple Silicon, Metal GPU)

### 10.1 Hex-tiling and RNM numeric checks ✓
- **Hex weights:** an EMIT bake of `W1+W2+W3` over a 4 m plane at 128² → **min 1.00000, max 1.00000**. The dominant weight was min 0.383, mean 0.863 at Contrast 4: most pixels are dominated by one tile and the transitions are narrow.
- **RNM:** baked `(0.5144, 0.5396, 0.9982)` vs Python reference `(0.5144, 0.5396, 0.9982)` — exact.
- **Visual:** contact sheet row 3, objects 2 vs 3: the plain image repeat shows an obvious grid of identical bright blobs, and the hex-tiled version removes the grid.
  Side effect at `Contrast=5`: high-contrast features can be cut into half-moons at hex seams. **Use Contrast 2–4** for high-contrast albedo and 4–6 for low-contrast rock and grass.

### 10.2 Edge-wear calibration
Emission probes on a 1 m cube rotated (0.5, 0.3, 0.6) rad, 160², object pixels only (film transparent, alpha > 0.99), 32 spp:

| Probe (Cycles) | shading | mesh Bevel mod | r / Distance | p90 | p99 | max |
|---|---|---|---|---|---|---|
| 1−dot(Bevel,N) | **smooth** | none | 0.02 / 0.05 | 0.000 | 0.000 | **0.000** |
| 1−dot(Bevel,N) | flat (= auto-smooth) | none | 0.01 | 0.000 | 0.045 | 0.088 |
| 1−dot(Bevel,N) | flat | none | 0.02 | 0.000 | 0.086 | 0.165 |
| 1−dot(Bevel,N) | flat | none | 0.05 | 0.005 | 0.165 | 0.285 |
| 1−dot(Bevel,N) | flat | 0.03 m × 4 seg | 0.05 | 0.006 | 0.013 | **0.026** |
| 1−dot(Bevel,N) | smooth | 0.03 m × 4 seg | 0.05 | 0.003 | 0.008 | 0.016 |
| 1−AO(inside) | flat | none | 0.05 | 0.131 | 0.416 | 0.664 |
| 1−AO(inside) | smooth | 0.03 m × 4 seg | 0.05 | 0.066 | 0.154 | 0.326 |
| Pointiness | smooth | none | – | 0.696 (constant) | | |
| Pointiness | smooth | none, Subsurf SIMPLE ×3 | – | 0.564 | 0.603 | 0.63 |

Conclusions: (1) Bevel-node wear **requires hard edges** and fails on geometry that was beveled for nice highlights, which is exactly the geometry `geometry.py` produces. (2) `AO inside` is the robust partner. (3) Pointiness is unusable on low-poly hard-surface meshes.
Close-up renders (§10.5) confirm visible chipped wear on both a hard cube (Bevel + AO-inside) and a Bevel-modifier cube (AO-inside dominates; subtler, so raise `strength` to 0.7–0.8 for heavier wear).

### 10.3 EEVEE vs Cycles probes
Same rig, EEVEE (`BLENDER_EEVEE`, 32 TAA samples):

| Probe | Cycles | EEVEE |
|---|---|---|
| 1−dot(Bevel,N), flat cube, r 0.05 | p99 0.165, max 0.285 | **0.000 everywhere** |
| Pointiness | 0.696 constant (cube) | **0.5 constant** (unsupported) |
| 1−AO(inside), flat cube, d 0.05 | p90 0.131, p99 0.416 | p90 0.150, p99 0.381 ✓ works |
| 1−AO(inside), pre-beveled cube | p90 0.066, p99 0.154 | p90 0.108, p99 0.214 ✓ works |

### 10.4 Bake run
Headless `bpy.ops.object.bake` on a 1 m plane, 256², 16 spp, Metal GPU. Values are the red channel over all pixels:

| Pattern | DIFFUSE(COLOR) min–max (std) | ROUGHNESS min–max (std) | NORMAL R std | AO |
|---|---|---|---|---|
| weathered_stone | 0.220–0.541 (0.075) | 0.710–0.933 (0.043) | 0.043 | 1.0 const |
| brushed_metal | **0.0 const (metal!)** | 0.271–0.396 (0.021) | 0.001 | 1.0 const |
| wet_asphalt | 0.016–0.235 (0.040) | **0.039–0.878 (0.334)** | 0.030 | 1.0 const |
| wood_grain | 0.271–0.596 (0.094) | 0.227–0.333 (0.024) | 0.001 | 1.0 const |
| ceramic_glaze | 0.145–0.169 (0.005) | 0.051–0.110 (0.011) | 0.000 | 1.0 const |
| woven_fabric | 0.357–0.459 (0.016) | 0.820–0.910 (0.010) | 0.024 | 1.0 const |
| frosted_glass | **0.0 const (transmission!)** | 0.231–0.420 (0.033) | 0.001 | 1.0 const |

Timing: the **first** bake of a session took 43.8 s (kernel/shader compilation). Every later map took **0.5–0.9 s**. Budget for the warm-up in `bake_procedural_pbr`.
Findings: (a) no pattern has flat roughness; every one has a non-zero roughness std. (b) DIFFUSE bakes are black for metallic and transmissive materials, so use the EMIT swap. (c) AO on an isolated plane is uniformly white. (d) Micro bumps with Distance ≤ 0.0005 barely register in an 8-bit 256² tangent normal bake (std 0.001), so bake normals at ≥ 2K, in EXR, or with a larger Bump Distance.

### 10.5 Contact sheet
A 1600×1200 Cycles render at 96 samples took 181 s, with other Blender jobs sharing the GPU. Rows: (brushed_metal, ceramic_glaze, weathered_stone, wood_grain) / (woven_fabric, wet_asphalt, frosted_glass, edge_wear) / (stone_displaced, tiled_plain, hex_tiled, asphalt_flat).
Observations: the strata, cracks and pits on the stone read correctly. Wood shows rings on the end grain and long grain on the sides. The ceramic coat reflects crisply with speckle. True displacement produces a broken silhouette on the sphere. The brushed-metal streaks are visible. At contact-sheet distance the weave is sub-pixel, so fabric reads only as sheen (expected; see close-ups).

Close-ups (400×300 each, 48 spp; 0.4 m beveled cubes or 0.6 m planes): brushed metal shows horizontal anisotropic streaks with a stretched highlight. Ceramic shows a crisp coat reflection. Stone shows pits, cracks and lighter weathered patches. Wood shows end-grain rings and long-grain figure on the side faces. The fabric weave is resolved as a regular over/under grid with sheen. Asphalt shows stone aggregate in a dark binder. Frosted glass shows a cloudy transmission with roughness variation. Edge wear shows paint chips exposing bare metal along the edges and corners.
Tuning applied after the first round of close-ups: aggregate binder threshold 0.25→0.38 (too sparse), wood ring Scale 2.2→6 (one ring per face), edge-mask noise breakup widened to 0..2.
The images are in the session scratchpad: `contact_sheet.png` and `closeups.png`. The scratchpad is not kept, so re-render with the appendix code to reproduce them.

---

## 11. Recommendations for `textures.py` implementation

1. Ship the `S()` socket helper and a small graph builder (`G`) in `textures.py` or `_compat.py`. **Set enum props before linking.** Always set Mix `Factor`.
2. `build_pbr_pattern(mat, pattern, scale=1.0, seed=0.0, **params)`: every pattern should expose `scale` (multiplies Mapping.Scale), `seed` (added to the coordinate as `Vector + seed·(17.3, 31.7, 47.1)`) and its main colours. Use `Object Info ▸ Random` as the per-instance seed.
3. Return a dict `{ 'base_color': socket, 'roughness': socket, 'height': socket, 'masks': {...} }` as well as wiring the BSDF, so that `bake_procedural_pbr` and `audit_materials` can introspect the result.
4. Gabor: `if bpy.app.version >= (4, 3, 0)`; else stretched FBM. Noise types: `>= (4, 1, 0)`; else `ShaderNodeTexMusgrave`.
5. The edge-wear builder defaults to `mode='BOTH'` (max of Bevel and AO-inside). It auto-selects `'INSIDE'` when the engine is EEVEE, and warns when Bevel is used on smooth-shaded meshes. A Geometry Nodes `Edge Angle` → stored attribute → `ShaderNodeAttribute` path is the export-safe option.
6. `bake_procedural_pbr` must use the EMIT-swap for metal albedo, metallic and custom masks; save normals as EXR; and remove the temporary image nodes.
7. Displacement helper: `mat.displacement_method='BOTH'` + Subsurf `use_adaptive_subdivision=True, adaptive_space='PIXEL', adaptive_pixel_size=1.0` + `Displacement(Midlevel=0 for zero-centred heights)`. Do **not** set the old `cycles.feature_set`.
8. Audit hooks for `audit_materials`: flag a Principled `Roughness` input with no link (flat roughness); Mix nodes whose `Factor_Float` is unlinked at 1.0 (likely a bug); Musgrave nodes (impossible in 5.x, but present in appended 4.0 files); Bevel/Pointiness under EEVEE.

---

## 12. Sources

- Blender 5.3.1 runtime introspection (primary; all ✓ items). Scripts: node dump, dynamic-socket matrix, prototype blueprint builder + renders + bakes.
- Heitz, E. & Neyret, F. (2018). *High-Performance By-Example Noise using a Histogram-Preserving Blending Operator.* HPG 2018.
- Mikkelsen, M. S. (2022). *Practical Real-Time Hex-Tiling.* JCGT 11(3). https://jcgt.org/published/0011/03/05/ — demo: https://github.com/mmikk/hextile-demo
- Barré-Brisebois, C. & Hill, S. (2012). *Blending in Detail* (Reoriented Normal Mapping). https://blog.selfshadow.com/publications/blending-in-detail/ (URL from memory, not re-fetched; the formula was verified numerically, §7)
- Golus, B. (2017). *Normal Mapping for a Triplanar Shader.* https://bgolus.medium.com/normal-mapping-for-a-triplanar-shader-10bf39dca05a (URL from memory, not re-fetched)
- Lagae, A. et al. (2009). *Procedural Noise using Sparse Gabor Convolution*; Tavernier, V. et al. (2019). *Making Gabor Noise Fast and Normalized* — ? the basis of `ShaderNodeTexGabor`, per the Blender 4.3 manual.
- Blender 4.1 release notes (Musgrave → Noise merge), Blender 4.3 release notes (Gabor texture), Blender 5.0 release notes (`use_nodes` deprecation, adaptive subdivision out of experimental) — ? INFERRED context; the resulting API state was verified in 5.3.1.


---

## Appendix A — Verified prototype source (helpers + all nine blueprints)

This is the exact code that produced every render and bake in §10, run in Blender 5.3.1 with `--background --factory-startup`.
It needs `import bpy, math` and is meant to be adapted directly into `textures.py`. The scene, render and test harness is omitted.

```python
import bpy, math

# ---------------------------------------------------------------- helpers
def S(sockets, key):
    """Socket lookup: identifier first (stable: 'A_Color', 'Result_Float', 'Orientation 2D'),
    then the first *enabled* socket with that display name."""
    if isinstance(key, int):
        return sockets[key]
    for s in sockets:
        if s.identifier == key:
            return s
    for s in sockets:
        if s.name == key and s.enabled:
            return s
    return sockets[key]


class G:
    """Tiny graph builder bound to a node tree."""
    def __init__(self, nt):
        self.nt, self.N, self.L = nt, nt.nodes, nt.links
        self.x = -1400

    def node(self, idname, loc=None, inputs=None, **props):
        n = self.N.new(idname)
        for k, v in props.items():          # enum/data_type FIRST so sockets resolve correctly
            setattr(n, k, v)
        n.location = loc or (self.x, 0)
        self.x += 40
        for k, v in (inputs or {}).items():
            self.set(n, k, v)
        return n

    def set(self, n, key, v):
        sock = S(n.inputs, key)
        if hasattr(v, "is_output") or isinstance(v, bpy.types.NodeSocket):
            self.L.new(v, sock)
        else:
            if sock.type == "RGBA" and isinstance(v, (tuple, list)) and len(v) == 3:
                v = (*v, 1.0)
            sock.default_value = v

    def out(self, n, key=0):
        return S(n.outputs, key)

    def link(self, a, b):
        self.L.new(a, b)

    # math sugar -----------------------------------------------------------
    def m(self, op, a, b=None, c=None, clamp=False):
        n = self.node("ShaderNodeMath", operation=op, use_clamp=clamp)
        for i, v in enumerate((a, b, c)):
            if v is not None:
                self.set(n, i, v)
        return n.outputs[0]

    def vm(self, op, a, b=None, scale=None):
        n = self.node("ShaderNodeVectorMath", operation=op)
        self.set(n, 0, a)
        if b is not None:
            self.set(n, 1, b)
        if scale is not None:
            self.set(n, "Scale", scale)
        return S(n.outputs, "Value" if op in ("DOT_PRODUCT", "LENGTH", "DISTANCE") else "Vector")

    def maprange(self, v, fmin, fmax, tmin=0.0, tmax=1.0, interp="LINEAR", clamp=True):
        n = self.node("ShaderNodeMapRange", data_type="FLOAT", interpolation_type=interp, clamp=clamp)
        for k, val in (("Value", v), ("From Min", fmin), ("From Max", fmax), ("To Min", tmin), ("To Max", tmax)):
            self.set(n, k, val)
        return n.outputs["Result"]

    def mix(self, data_type, fac, a, b, blend="MIX", clamp_result=False):
        n = self.node("ShaderNodeMix", data_type=data_type, blend_type=blend, clamp_result=clamp_result)
        suffix = {"FLOAT": "Float", "VECTOR": "Vector", "RGBA": "Color"}[data_type]
        self.set(n, "Factor_Float", fac)          # NB default Factor is 1.0 in 5.3 — always set it
        self.set(n, "A_" + suffix, a)
        self.set(n, "B_" + suffix, b)
        return S(n.outputs, "Result_" + suffix)

    def ramp(self, fac, stops):
        n = self.node("ShaderNodeValToRGB")
        cr = n.color_ramp
        while len(cr.elements) > len(stops):
            cr.elements.remove(cr.elements[-1])
        while len(cr.elements) < len(stops):
            cr.elements.new(0.5)
        for el, (pos, col) in zip(cr.elements, stops):
            el.position = pos
            el.color = (*col, 1.0) if len(col) == 3 else col
        self.set(n, "Fac", fac)
        return n.outputs["Color"]

    def noise(self, vec, scale, detail=2.0, rough=0.5, lac=2.0, distortion=0.0, ntype="FBM", dims="3D",
              normalize=True, offset=None, gain=None):
        n = self.node("ShaderNodeTexNoise", noise_type=ntype, noise_dimensions=dims, normalize=normalize)
        self.set(n, "Vector", vec)
        for k, v in (("Scale", scale), ("Detail", detail), ("Roughness", rough), ("Lacunarity", lac), ("Distortion", distortion)):
            self.set(n, k, v)
        if offset is not None: self.set(n, "Offset", offset)
        if gain is not None: self.set(n, "Gain", gain)
        return n

    def voronoi(self, vec, scale, feature="F1", distance="EUCLIDEAN", detail=0.0, rough=0.5, randomness=1.0, dims="3D"):
        n = self.node("ShaderNodeTexVoronoi", feature=feature, distance=distance, voronoi_dimensions=dims)
        self.set(n, "Vector", vec)
        for k, v in (("Scale", scale), ("Detail", detail), ("Roughness", rough), ("Randomness", randomness)):
            self.set(n, k, v)
        return n

    def bump(self, height, strength, distance, normal=None, filter_width=0.1):
        n = self.node("ShaderNodeBump")
        self.set(n, "Height", height)
        self.set(n, "Strength", strength)
        self.set(n, "Distance", distance)
        self.set(n, "Filter Width", filter_width)
        if normal is not None:
            self.set(n, "Normal", normal)
        return n.outputs["Normal"]


def new_material(name):
    mat = bpy.data.materials.new(name)
    # 5.x: materials get a node tree (Principled + Output) on creation; use_nodes is deprecated (removed in 6.0)
    if mat.node_tree is None:  # 4.x path
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    out = next(n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    return mat, G(nt), bsdf, out


def coords(g, kind="OBJECT", scale=(1, 1, 1), rotation=(0, 0, 0)):
    tc = g.node("ShaderNodeTexCoord")
    mp = g.node("ShaderNodeMapping", vector_type="POINT")
    g.link(S(tc.outputs, {"OBJECT": "Object", "UV": "UV", "GENERATED": "Generated"}[kind]), mp.inputs["Vector"])
    mp.inputs["Scale"].default_value = scale
    mp.inputs["Rotation"].default_value = rotation
    return mp.outputs["Vector"]


def lin(c):  # sRGB -> linear for authoring colors
    def f(x):
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    return tuple(f(v) for v in c)

# ---------------------------------------------------------------- patterns

def brushed_metal(color=(0.56, 0.57, 0.58), aniso=0.65, rough_lo=0.16, rough_hi=0.32):
    mat, g, b, out = new_material("BP_brushed_metal")
    v = coords(g)
    # micro: Gabor 2D, fully anisotropic streaks along X (Blender 4.3+). 2D uses X/Y of the vector.
    gab = g.node("ShaderNodeTexGabor", gabor_type="2D",
                 inputs={"Vector": v, "Scale": 60.0, "Frequency": 12.0, "Anisotropy": 1.0, "Orientation 2D": 0.0})
    streak = g.maprange(S(gab.outputs, "Value"), -0.6, 0.6)            # Gabor Value is signed ~[-1,1]
    # meso: stretched noise streaks (also the 4.0–4.2 fallback): squash X, keep Y/Z high frequency
    sv = g.vm("MULTIPLY", v, (2.0, 220.0, 220.0))
    meso = g.noise(sv, 1.0, detail=6, rough=0.6).outputs["Fac"]
    # macro: smudges / tarnish
    macro = g.noise(v, 2.5, detail=4, rough=0.55).outputs["Fac"]
    macro_m = g.maprange(macro, 0.35, 0.7)
    r = g.maprange(g.m("ADD", g.m("MULTIPLY", streak, 0.6), g.m("MULTIPLY", meso, 0.4)), 0.0, 1.0, rough_lo, rough_hi)
    r = g.m("ADD", r, g.m("MULTIPLY", macro_m, 0.12))
    g.set(b, "Roughness", r)
    tarnish = g.mix("RGBA", g.m("MULTIPLY", macro_m, 0.35), color, lin((0.52, 0.48, 0.42)))
    g.set(b, "Base Color", tarnish)
    g.set(b, "Metallic", 1.0)
    g.set(b, "Anisotropic", aniso)
    tan = g.node("ShaderNodeTangent", direction_type="RADIAL", axis="X")   # grooves run along object X
    g.set(b, "Tangent", tan.outputs["Tangent"])
    g.set(b, "Normal", g.bump(g.m("ADD", g.m("MULTIPLY", streak, 0.7), g.m("MULTIPLY", meso, 0.3)), 0.08, 0.0005))
    return mat


def ceramic_glaze(color=lin((0.18, 0.36, 0.52)), speckle=lin((0.08, 0.07, 0.06))):
    mat, g, b, out = new_material("BP_ceramic_glaze")
    v = coords(g)
    macro = g.noise(v, 2.0, detail=3, rough=0.5).outputs["Fac"]                     # pooling / thickness
    col = g.mix("RGBA", g.maprange(macro, 0.3, 0.7, 0.0, 0.6), color, tuple(c * 0.55 for c in color))
    vor = g.voronoi(v, 180.0, feature="F1", randomness=1.0)
    spk_mask = g.maprange(vor.outputs["Distance"], 0.0, 0.09, 1.0, 0.0)                 # tiny dots
    rnd = S(vor.outputs, "Color")
    spk_sel = g.m("GREATER_THAN", S(g.node("ShaderNodeSeparateColor", inputs={"Color": rnd}).outputs, "Red"), 0.82)
    spk = g.m("MULTIPLY", spk_mask, spk_sel)
    g.set(b, "Base Color", g.mix("RGBA", spk, col, speckle))
    peel = g.noise(v, 90.0, detail=2, rough=0.4).outputs["Fac"]                      # orange peel (micro)
    rough = g.maprange(macro, 0.3, 0.7, 0.06, 0.16)
    g.set(b, "Roughness", g.m("ADD", rough, g.m("MULTIPLY", spk, 0.35)))
    g.set(b, "Coat Weight", 1.0)
    g.set(b, "Coat Roughness", g.maprange(macro, 0.3, 0.7, 0.02, 0.06))
    g.set(b, "Coat IOR", 1.52)
    n_peel = g.bump(peel, 0.04, 0.001)
    g.set(b, "Coat Normal", n_peel)
    g.set(b, "Normal", g.bump(spk, 0.25, 0.0005))
    return mat


def weathered_stone(base=lin((0.55, 0.50, 0.44)), dark=lin((0.30, 0.27, 0.24)), displace=False):
    mat, g, b, out = new_material("BP_weathered_stone" + ("_disp" if displace else ""))
    v = coords(g)
    # macro: strata bands warped by noise + large color patches
    warp = g.noise(v, 0.8, detail=3, rough=0.5).outputs["Color"]
    vw = g.vm("ADD", v, g.vm("SCALE", warp, scale=0.35))
    wave = g.node("ShaderNodeTexWave", wave_type="BANDS", bands_direction="Z", wave_profile="SIN",
                  inputs={"Vector": vw, "Scale": 1.6, "Distortion": 4.0, "Detail": 4.0, "Detail Scale": 1.5})
    strata = wave.outputs["Fac"]
    patch = g.noise(v, 1.2, detail=5, rough=0.6).outputs["Fac"]
    col = g.ramp(g.m("ADD", g.m("MULTIPLY", strata, 0.5), g.m("MULTIPLY", patch, 0.5)),
                 [(0.25, dark), (0.5, base), (0.75, tuple(min(c * 1.15, 0.8) for c in base))])
    # meso: erosion cracks (ridged multifractal) + Voronoi pits
    ridged = g.noise(v, 3.0, detail=6, rough=0.55, ntype="RIDGED_MULTIFRACTAL", normalize=False, offset=1.0, gain=2.0).outputs["Fac"]
    cracks = g.maprange(ridged, 0.75, 1.0, 0.0, 1.0)   # ridged peaks -> thin crack lines (empirically ~0..1.4 raw)
    pits_v = g.voronoi(v, 22.0, feature="F1", randomness=1.0)
    pits = g.maprange(pits_v.outputs["Distance"], 0.0, 0.18, 1.0, 0.0, interp="SMOOTHSTEP")
    pit_sel = g.m("GREATER_THAN", S(g.node("ShaderNodeSeparateColor", inputs={"Color": S(pits_v.outputs, "Color")}).outputs, "Red"), 0.6)
    pits = g.m("MULTIPLY", pits, pit_sel)
    # micro: grain
    grain = g.noise(v, 260.0, detail=8, rough=0.7).outputs["Fac"]
    # cavity dirt (Cycles AO, local only)
    ao = g.node("ShaderNodeAmbientOcclusion", samples=16, only_local=True, inputs={"Distance": 0.08})
    cav = g.maprange(S(ao.outputs, "AO"), 0.4, 1.0, 1.0, 0.0)
    dirt = g.m("MAXIMUM", g.m("MAXIMUM", cav, g.m("MULTIPLY", pits, 0.8)), g.m("MULTIPLY", cracks, 0.7))
    col = g.mix("RGBA", g.m("MULTIPLY", dirt, 0.6), col, lin((0.12, 0.10, 0.08)))
    col = g.mix("RGBA", g.m("MULTIPLY", grain, 0.25), col, (0, 0, 0), blend="OVERLAY")
    g.set(b, "Base Color", col)
    rough = g.maprange(patch, 0.3, 0.7, 0.62, 0.88)
    g.set(b, "Roughness", g.m("ADD", rough, g.m("MULTIPLY", dirt, 0.1), clamp=True))
    height = g.m("SUBTRACT", g.m("SUBTRACT", g.m("ADD", g.m("MULTIPLY", strata, 0.3), g.m("MULTIPLY", grain, 0.15)),
                                  g.m("MULTIPLY", pits, 0.6)), g.m("MULTIPLY", cracks, 0.5))
    if displace:
        mat.displacement_method = "BOTH"                 # true displacement + residual bump
        d = g.node("ShaderNodeDisplacement", space="OBJECT", inputs={"Height": height, "Midlevel": 0.0, "Scale": 0.04})
        g.link(d.outputs["Displacement"], out.inputs["Displacement"])
        g.set(b, "Normal", g.bump(grain, 0.3, 0.002))
    else:
        n_micro = g.bump(grain, 0.25, 0.002)
        g.set(b, "Normal", g.bump(height, 0.6, 0.02, normal=n_micro))   # chained bump: meso on top of micro
    return mat


def wood_grain(light=lin((0.62, 0.42, 0.25)), dark=lin((0.32, 0.18, 0.09)), varnished=True):
    mat, g, b, out = new_material("BP_wood_grain")
    v = coords(g)
    # growth-ring distortion: low-freq noise stretched along the grain (X)
    dn = g.noise(g.vm("MULTIPLY", v, (0.25, 1.5, 1.5)), 1.0, detail=3, rough=0.5).outputs["Color"]
    vd = g.vm("ADD", v, g.vm("SCALE", g.vm("SUBTRACT", dn, (0.5, 0.5, 0.5)), scale=0.25))
    rings = g.node("ShaderNodeTexWave", wave_type="RINGS", rings_direction="X", wave_profile="SAW",
                   inputs={"Vector": vd, "Scale": 6.0, "Distortion": 1.5, "Detail": 3.0, "Detail Scale": 2.0})
    ring = g.m("POWER", rings.outputs["Fac"], 2.2)                                     # sharp latewood edge
    fiber = g.noise(g.vm("MULTIPLY", v, (1.5, 90.0, 90.0)), 1.0, detail=6, rough=0.6).outputs["Fac"]
    t = g.m("ADD", g.m("MULTIPLY", ring, 0.8), g.m("MULTIPLY", fiber, 0.25), clamp=True)
    col = g.ramp(t, [(0.15, light), (0.75, dark)])
    macro = g.noise(v, 0.7, detail=2).outputs["Fac"]
    col = g.mix("RGBA", g.maprange(macro, 0.35, 0.65, 0.0, 0.25), col, tuple(c * 0.75 for c in dark), blend="MULTIPLY")
    g.set(b, "Base Color", col)
    # pores: elongated dark ticks along the grain
    pores_n = g.noise(g.vm("MULTIPLY", v, (6.0, 160.0, 160.0)), 1.0, detail=1, rough=0.5).outputs["Fac"]
    pores = g.maprange(pores_n, 0.62, 0.70, 0.0, 1.0)
    if varnished:
        g.set(b, "Roughness", g.maprange(t, 0.0, 1.0, 0.35, 0.55))
        g.set(b, "Coat Weight", 0.8)
        g.set(b, "Coat Roughness", g.maprange(macro, 0.3, 0.7, 0.04, 0.12))
    else:
        g.set(b, "Roughness", g.maprange(t, 0.0, 1.0, 0.62, 0.82))
    g.set(b, "Normal", g.bump(g.m("SUBTRACT", g.m("MULTIPLY", ring, 0.3), pores), 0.2, 0.0015))
    return mat


def woven_fabric(color=lin((0.45, 0.12, 0.10)), threads_per_m=160.0):
    mat, g, b, out = new_material("BP_woven_fabric")
    v = coords(g)
    sep = g.node("ShaderNodeSeparateXYZ", inputs={"Vector": v})
    u = g.m("MULTIPLY", sep.outputs["X"], threads_per_m)
    w = g.m("MULTIPLY", sep.outputs["Y"], threads_per_m)
    fu, fw = g.m("FRACT", u), g.m("FRACT", w)
    cu, cw = g.m("FLOOR", u), g.m("FLOOR", w)
    parity = g.m("FLOORED_MODULO", g.m("ADD", cu, cw), 2.0)                             # plain weave over/under
    warp = g.m("SINE", g.m("MULTIPLY", fu, math.pi))                                    # thread cross-section
    weft = g.m("SINE", g.m("MULTIPLY", fw, math.pi))
    # along-thread bulge so the over-thread dives at its cell ends
    warp_h = g.m("MULTIPLY", warp, g.m("SINE", g.m("MULTIPLY", fw, math.pi)))
    weft_h = g.m("MULTIPLY", weft, g.m("SINE", g.m("MULTIPLY", fu, math.pi)))
    height = g.mix("FLOAT", parity, warp_h, weft_h)
    # fibre noise stretched along each thread direction
    fib_u = g.noise(g.vm("MULTIPLY", v, (threads_per_m * 0.5, threads_per_m * 8, 40.0)), 1.0, detail=4).outputs["Fac"]
    fib_w = g.noise(g.vm("MULTIPLY", v, (threads_per_m * 8, threads_per_m * 0.5, 40.0)), 1.0, detail=4).outputs["Fac"]
    fib = g.mix("FLOAT", parity, fib_u, fib_w)
    # per-thread dye variation (white noise hashed on thread index)
    tid = g.mix("FLOAT", parity, cu, cw)
    wn = g.node("ShaderNodeTexWhiteNoise", noise_dimensions="1D", inputs={"W": tid})
    dye = g.maprange(S(wn.outputs, "Value"), 0.0, 1.0, 0.85, 1.1)
    macro = g.maprange(g.noise(v, 1.5, detail=3).outputs["Fac"], 0.3, 0.7, 0.9, 1.05)
    col = g.vm("SCALE", color, scale=g.m("MULTIPLY", g.m("MULTIPLY", dye, macro), g.maprange(height, 0, 1, 0.65, 1.0)))
    g.set(b, "Base Color", col)
    g.set(b, "Roughness", g.maprange(fib, 0.3, 0.7, 0.78, 0.95))
    g.set(b, "Sheen Weight", 0.8)
    g.set(b, "Sheen Roughness", 0.45)
    g.set(b, "Sheen Tint", (1.0, 0.92, 0.9, 1.0))
    g.set(b, "Normal", g.bump(g.m("ADD", height, g.m("MULTIPLY", fib, 0.25)), 0.6, 0.0008))
    return mat


def wet_asphalt(puddle_coverage=0.45):
    mat, g, b, out = new_material("BP_wet_asphalt")
    v = coords(g)
    agg = g.voronoi(v, 120.0, feature="F1", randomness=1.0)
    stone = S(g.node("ShaderNodeSeparateColor", inputs={"Color": S(agg.outputs, "Color")}).outputs, "Red")
    binder = g.maprange(agg.outputs["Distance"], 0.38, 0.52, 0.0, 1.0)              # gaps between stones = bitumen
    col = g.mix("RGBA", stone, lin((0.09, 0.09, 0.09)), lin((0.20, 0.19, 0.18)))
    col = g.mix("RGBA", binder, col, lin((0.035, 0.035, 0.037)))
    micro = g.noise(v, 450.0, detail=6, rough=0.65).outputs["Fac"]
    # puddle mask: low-frequency noise thresholded with a soft damp rim
    pn = g.noise(v, 0.5, detail=4, rough=0.55).outputs["Fac"]
    lo = 1.0 - puddle_coverage
    wet = g.maprange(pn, lo - 0.03, lo + 0.03, 0.0, 1.0, interp="SMOOTHSTEP")         # standing water
    damp = g.maprange(pn, lo - 0.12, lo, 0.0, 1.0, interp="SMOOTHSTEP")               # darkened damp rim
    col = g.mix("RGBA", g.m("MULTIPLY", g.m("MAXIMUM", wet, damp), 0.55), col, (0, 0, 0), blend="MULTIPLY")
    g.set(b, "Base Color", col)
    dry_r = g.maprange(micro, 0.3, 0.7, 0.80, 0.92)
    r = g.mix("FLOAT", damp, dry_r, 0.35)
    r = g.mix("FLOAT", wet, r, 0.04)
    g.set(b, "Roughness", r)
    h = g.m("ADD", g.m("MULTIPLY", binder, -0.6), g.m("MULTIPLY", micro, 0.4))
    g.set(b, "Normal", g.bump(h, g.m("MULTIPLY", g.m("SUBTRACT", 1.0, wet), 0.5), 0.003))   # water flattens normals
    return mat


def frosted_glass(tint=(0.92, 0.95, 0.95), thin_wall=False):
    mat, g, b, out = new_material("BP_frosted_glass")
    v = coords(g)
    smudge = g.noise(v, 3.0, detail=4, rough=0.55).outputs["Fac"]
    g.set(b, "Base Color", tint)
    g.set(b, "Transmission Weight", 1.0)
    g.set(b, "IOR", 1.5)
    g.set(b, "Roughness", g.maprange(smudge, 0.3, 0.7, 0.22, 0.42))
    g.set(b, "Thin Wall", thin_wall)
    sand = g.noise(v, 900.0, detail=4, rough=0.7).outputs["Fac"]
    g.set(b, "Normal", g.bump(sand, 0.08, 0.0003))
    return mat

# ------------------------------------------------------------ hex tiling

def build_hex_tiling_group(name="Blendy_HexTile"):
    if name in bpy.data.node_groups:
        return bpy.data.node_groups[name]
    ng = bpy.data.node_groups.new(name, "ShaderNodeTree")
    itf = ng.interface
    itf.new_socket("Vector", in_out="INPUT", socket_type="NodeSocketVector")
    s_hex = itf.new_socket("Hex Scale", in_out="INPUT", socket_type="NodeSocketFloat"); s_hex.default_value = 1.0
    s_rot = itf.new_socket("Rotation", in_out="INPUT", socket_type="NodeSocketFloat"); s_rot.default_value = 1.0
    s_rot.min_value, s_rot.max_value = 0.0, 1.0
    s_off = itf.new_socket("Offset", in_out="INPUT", socket_type="NodeSocketFloat"); s_off.default_value = 1.0
    s_con = itf.new_socket("Contrast", in_out="INPUT", socket_type="NodeSocketFloat"); s_con.default_value = 4.0
    s_seed = itf.new_socket("Seed", in_out="INPUT", socket_type="NodeSocketFloat"); s_seed.default_value = 0.0
    for i in (1, 2, 3):
        itf.new_socket(f"UV{i}", in_out="OUTPUT", socket_type="NodeSocketVector")
    for i in (1, 2, 3):
        itf.new_socket(f"W{i}", in_out="OUTPUT", socket_type="NodeSocketFloat")
    for i in (1, 2, 3):
        itf.new_socket(f"Angle{i}", in_out="OUTPUT", socket_type="NodeSocketFloat")
    g = G(ng)
    gi = g.node("NodeGroupInput", loc=(-1800, 0))
    go = g.node("NodeGroupOutput", loc=(1400, 0))
    V = gi.outputs["Vector"]
    # 1. triangle grid (Heitz & Neyret 2018 / Mikkelsen 2022): scale by 2*sqrt(3), skew
    hv = g.vm("SCALE", V, scale=g.m("MULTIPLY", gi.outputs["Hex Scale"], 2.0 * math.sqrt(3.0)))
    sp = g.node("ShaderNodeSeparateXYZ", inputs={"Vector": hv})
    x, y = sp.outputs["X"], sp.outputs["Y"]
    sx = g.m("MULTIPLY_ADD", y, -0.57735027, x)          # x - y/sqrt(3)
    sy = g.m("MULTIPLY", y, 1.15470054)                  # 2y/sqrt(3)
    bx, by = g.m("FLOOR", sx), g.m("FLOOR", sy)
    fx, fy = g.m("SUBTRACT", sx, bx), g.m("SUBTRACT", sy, by)
    fz = g.m("SUBTRACT", g.m("SUBTRACT", 1.0, fx), fy)
    s = g.m("GREATER_THAN", fz, 0.0)                     # 1 = lower triangle
    ns = g.m("SUBTRACT", 1.0, s)
    w = [g.m("ABSOLUTE", fz), g.m("ABSOLUTE", g.m("SUBTRACT", ns, fy)), g.m("ABSOLUTE", g.m("SUBTRACT", ns, fx))]
    verts = [(g.m("ADD", bx, ns), g.m("ADD", by, ns)),
             (g.m("ADD", bx, ns), g.m("ADD", by, s)),
             (g.m("ADD", bx, s), g.m("ADD", by, ns))]
    # 2. contrast-sharpened, renormalised weights
    wp = [g.m("POWER", wi, gi.outputs["Contrast"]) for wi in w]
    tot = g.m("MAXIMUM", g.m("ADD", g.m("ADD", wp[0], wp[1]), wp[2]), 1e-6)
    # 3. per-vertex random rotation + offset via White Noise hash of the integer vertex id
    for i, (vx, vy) in enumerate(verts, 1):
        vid = g.node("ShaderNodeCombineXYZ", inputs={"X": vx, "Y": vy, "Z": gi.outputs["Seed"]}).outputs["Vector"]
        wn = g.node("ShaderNodeTexWhiteNoise", noise_dimensions="3D", inputs={"Vector": vid})
        rnd = S(wn.outputs, "Color")
        rs = g.node("ShaderNodeSeparateColor", inputs={"Color": rnd})
        ang = g.m("MULTIPLY", g.m("MULTIPLY", S(rs.outputs, "Blue"), 2.0 * math.pi), gi.outputs["Rotation"])
        rot = g.node("ShaderNodeVectorRotate", rotation_type="Z_AXIS", inputs={"Vector": V, "Angle": ang})
        off = g.vm("SCALE", g.vm("MULTIPLY", rnd, (1.0, 1.0, 0.0)), scale=g.m("MULTIPLY", gi.outputs["Offset"], 8.0))
        uv = g.vm("ADD", rot.outputs["Vector"], off)
        g.link(uv, go.inputs[f"UV{i}"])
        g.link(g.m("DIVIDE", wp[i - 1], tot), go.inputs[f"W{i}"])
        g.link(ang, go.inputs[f"Angle{i}"])
    return ng


def hex_sample(g, vec, sampler, hex_scale=1.0, rotation=1.0, contrast=4.0):
    """sampler(g, uv_socket) -> color/vector socket. Returns weighted blend (Vector socket)."""
    grp = g.node("ShaderNodeGroup")
    grp.node_tree = build_hex_tiling_group()
    g.set(grp, "Vector", vec)
    g.set(grp, "Hex Scale", hex_scale)
    g.set(grp, "Rotation", rotation)
    g.set(grp, "Contrast", contrast)
    acc = None
    for i in (1, 2, 3):
        c = sampler(g, grp.outputs[f"UV{i}"])
        term = g.vm("SCALE", c, scale=grp.outputs[f"W{i}"])
        acc = term if acc is None else g.vm("ADD", acc, term)
    return acc, grp


def image_sampler(img):
    def f(g, uv):
        t = g.node("ShaderNodeTexImage", interpolation="Linear", extension="REPEAT")
        t.image = img
        g.set(t, "Vector", uv)
        return t.outputs["Color"]
    return f


def tiled_test_image():  # test fixture only
    # a deliberately recognisable tile (rocks with one bright "hero" blob) to expose repetition
    img = bpy.data.images.new("bp_tile", 256, 256)
    import random
    random.seed(4)
    px = [0.0] * (256 * 256 * 4)
    blobs = [(random.random(), random.random(), random.uniform(0.03, 0.08), random.uniform(0.2, 0.55)) for _ in range(40)]
    blobs.append((0.3, 0.6, 0.12, 0.95))
    for j in range(256):
        for i in range(256):
            u, v = i / 256, j / 256
            val = 0.12
            for (bu, bv, r, c) in blobs:
                du = min(abs(u - bu), 1 - abs(u - bu)); dv = min(abs(v - bv), 1 - abs(v - bv))
                if du * du + dv * dv < r * r:
                    val = c
            k = (j * 256 + i) * 4
            px[k:k + 4] = [val, val * 0.9, val * 0.8, 1.0]
    img.pixels.foreach_set(px)
    img.pack()
    return img


def hex_demo(use_hex):
    mat, g, b, out = new_material("BP_hex_" + ("on" if use_hex else "off"))
    img = bpy.data.images.get("bp_tile") or tiled_test_image()
    v = coords(g, "OBJECT", scale=(2.5, 2.5, 2.5))
    if use_hex:
        col, _ = hex_sample(g, v, image_sampler(img), hex_scale=1.0, rotation=1.0, contrast=5.0)
    else:
        col = image_sampler(img)(g, v)
    g.set(b, "Base Color", col)
    g.set(b, "Roughness", 0.7)
    return mat

# ------------------------------------------------------------ edge wear

def build_edge_wear_mask(g, bevel_radius=0.015, ao_distance=0.15, noise_scale=8.0, strength=0.6, mode="BOTH"):
    """Returns (wear, cavity) float sockets.
    mode: 'BEVEL'  -> 1-dot(Bevel.Normal, N): Cycles only, needs HARD edges (flat / sharp-marked), ~0 on smooth or pre-beveled meshes
          'INSIDE' -> 1-AO(inside=True): Cycles + EEVEE, works on pre-beveled meshes
          'BOTH'   -> max of the two (default)"""
    geo = g.node("ShaderNodeNewGeometry")
    parts = []
    if mode in ("BEVEL", "BOTH"):
        bev = g.node("ShaderNodeBevel", samples=8, inputs={"Radius": bevel_radius})
        d = g.vm("DOT_PRODUCT", bev.outputs["Normal"], S(geo.outputs, "Normal"))
        # measured: max(1-dot) on a 90deg hard edge = 0.088 (r=.01), 0.165 (r=.02), 0.285 (r=.05)
        parts.append(g.maprange(g.m("SUBTRACT", 1.0, d), 0.0, 0.12))
    if mode in ("INSIDE", "BOTH"):
        aoi = g.node("ShaderNodeAmbientOcclusion", samples=16, inside=True, only_local=True,
                     inputs={"Distance": max(bevel_radius * 2.0, 0.01)})
        # measured 1-AO_inside (d=.05): p90 0.13, p99 0.42 on a 1 m cube
        parts.append(g.maprange(g.m("SUBTRACT", 1.0, S(aoi.outputs, "AO")), 0.05, 0.35))
    edge = parts[0] if len(parts) == 1 else g.m("MAXIMUM", parts[0], parts[1])
    tc = g.node("ShaderNodeTexCoord")
    nz = g.noise(S(tc.outputs, "Object"), noise_scale, detail=10, rough=0.7).outputs["Fac"]
    score = g.m("MULTIPLY", edge, g.maprange(nz, 0.35, 0.65, 0.0, 2.0))
    thr = 1.0 - strength * 0.8
    wear = g.maprange(score, thr, thr + 0.08, 0.0, 1.0, interp="SMOOTHSTEP")
    ao = g.node("ShaderNodeAmbientOcclusion", samples=16, only_local=True, inputs={"Distance": ao_distance})
    cavity = g.maprange(S(ao.outputs, "AO"), 0.5, 1.0, 1.0, 0.0)
    return wear, cavity


def painted_metal_worn(mode="BOTH"):
    mat, g, b, out = new_material("BP_edge_wear_" + mode)
    wear, cav = build_edge_wear_mask(g, bevel_radius=0.02, strength=0.6, mode=mode)
    paint = lin((0.55, 0.12, 0.07))
    steel = (0.55, 0.55, 0.56)
    col = g.mix("RGBA", wear, paint, steel)
    col = g.mix("RGBA", g.m("MULTIPLY", cav, 0.7), col, lin((0.08, 0.06, 0.05)))
    g.set(b, "Base Color", col)
    g.set(b, "Metallic", wear)
    g.set(b, "Roughness", g.mix("FLOAT", wear, 0.42, 0.22))
    g.set(b, "Normal", g.bump(g.m("SUBTRACT", 1.0, wear), 0.4, 0.0004))       # paint-chip step
    return mat

# ------------------------------------------------------------ RNM

def build_rnm_group(name="Blendy_RNM"):
    """Reoriented Normal Mapping (Barré-Brisebois & Hill 2012) on tangent-space normal-map COLORS.
    Inputs Base/Detail colours (0..1 encoded); output encoded colour -> feed a Normal Map node."""
    if name in bpy.data.node_groups:
        return bpy.data.node_groups[name]
    ng = bpy.data.node_groups.new(name, "ShaderNodeTree")
    for n in ("Base", "Detail"):
        s = ng.interface.new_socket(n, in_out="INPUT", socket_type="NodeSocketColor")
        s.default_value = (0.5, 0.5, 1.0, 1.0)
    ng.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    g = G(ng)
    gi, go = g.node("NodeGroupInput"), g.node("NodeGroupOutput")
    t = g.vm("MULTIPLY_ADD", gi.outputs["Base"], (2, 2, 2))
    S(t.node.inputs, 2).default_value = (-1, -1, 0)
    u = g.vm("MULTIPLY_ADD", gi.outputs["Detail"], (-2, -2, 2))
    S(u.node.inputs, 2).default_value = (1, 1, -1)
    tz = g.node("ShaderNodeSeparateXYZ", inputs={"Vector": t}).outputs["Z"]
    r = g.vm("SUBTRACT", g.vm("SCALE", t, scale=g.vm("DOT_PRODUCT", t, u)), g.vm("SCALE", u, scale=tz))
    enc = g.vm("MULTIPLY_ADD", g.vm("NORMALIZE", r), (0.5, 0.5, 0.5))
    S(enc.node.inputs, 2).default_value = (0.5, 0.5, 0.5)
    g.link(enc, go.inputs["Color"])
    return ng
```
