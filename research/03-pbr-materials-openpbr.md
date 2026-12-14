# Research Report 03: PBR Materials & OpenPBR (Principled BSDF) in Blender 5.3.1

> **Research Track:** 03/14 — Physically Based Material Authoring, OpenPBR Layering & Blender 5.3.1 Principled BSDF Empirical Reference  
> **Verified Runtime:** Blender `5.3.1` (`hash 6dba84d904e6`, built `2026-12-08`, macOS Apple Silicon)  
> **Primary Sources:** Empirical `bpy` inspection of Blender 5.3.1, Blender 5.3 Official Manual (`principled.html`), Academy Software Foundation OpenPBR Surface Spec, TexelAtlas PBR guides (`guides/blender.md`, `disney-principled-brdf`, `openpbr-surface`, `clearcoat-layer`, `anisotropic-ggx`, `charlie-sheen`, `thin-film-iridescence`, `oren-nayar`, `kulla-conty-multiscatter`, `christensen-burley-sss`), and `physicallybased.info` API v2.2 (CC0 1.0).  
> **Downstream Consumers:** `skills/blender-production/tools/materials.py`, `skills/blender-production/tools/_compat.py`, `skills/blender-production/tools/textures.py`, and skill reference docs.

---

## Executive Summary of Critical Findings

1. **Blender 5.3.1's `Principled BSDF` is OpenPBR-aligned and exposes 34 input sockets (`00–33`) and 2 enum properties (`distribution`, `subsurface_method`).** New 5.x production sockets include `Thin Wall` (boolean), `Diffuse Roughness` (Oren-Nayar, Cycles-only), `Transmission Dispersion Scale` + `Transmission Dispersion Abbe Number` (Cycles-only), and `Thin Film Thickness` (nanometers, Cycles-only) + `Thin Film IOR`.
2. **`Material.use_nodes` is formally deprecated in Blender 5.3.1 and emits `DeprecationWarning: 'Material.use_nodes' is expected to be removed in Blender 6.0` on BOTH read and write.** Newly created materials (`bpy.data.materials.new()`) ALREADY have a valid `mat.node_tree` populated with `Principled BSDF` + `Material Output`; setting `mat.use_nodes = False` is a silent no-op. In `_compat.py`, check `if mat.node_tree is not None: return mat.node_tree` **before** ever touching `mat.use_nodes` (fallback only for Blender 4.x).
3. **Critical `KeyError` gotcha on disabled sockets (`Subsurface IOR`):** In Blender 5.3.1, `bsdf.inputs[12]` (`Subsurface IOR`) has `enabled=False, is_unavailable=True` whenever `subsurface_method` is `'RANDOM_WALK'` (default), `'BURLEY'`, or `'RANDOM_WALK_LEGACY'`. Crucially, **`'Subsurface IOR' in bsdf.inputs` returns `False`** and `bsdf.inputs['Subsurface IOR']` raises `KeyError` until `bsdf.subsurface_method = 'RANDOM_WALK_SKIN'` is assigned FIRST.
4. **No `sheen_distribution` property exists on `ShaderNodeBsdfPrincipled`.** Contrary to legacy 4.x/third-party summaries, `Principled BSDF` has no sheen enum toggle — it unconditionally uses the physically-based Charlie / Microfiber sheen model (`MICROFIBER`, Estevez & Kulla 2017). Only the standalone `ShaderNodeBsdfSheen` node exposes `distribution` (`'MICROFIBER'` default vs `'ASHIKHMIN'`).
5. **`Subsurface Scale` default is `0.005` m (5 mm), not `0.05` m.** And Python assignments to `bsdf.inputs[...].default_value` perform **no hard clamping** (e.g., setting `Roughness = -10.0` or `1e6` succeeds silently), so `materials.py` must clamp all physical parameters explicitly.
6. **Anti-plastic look-dev discipline rests on three quantitative pillars:** (a) strictly linear Rec.709 albedo bounds (`0.02–0.05` darks, `<= 0.85` opaque dielectric whites, measured conductor `F0` + `F82` edge tint via `Specular Tint`), (b) full-spectrum roughness dynamic range across a scene (`<= 0.08` specular heroes up to `>= 0.80` matte surfaces, avoiding the cheap-CG `0.4–0.6` plastic collapse) with macro+micro variation maps, and (c) physically stacked OpenPBR layers (Coat, Charlie Sheen, Random Walk SSS, Thin Wall, Dispersion, Thin Film, Anisotropy) rendered under `AgX` or `Khronos PBR Neutral`.

---

## 1. Physically Based Material Authoring: Theory & Quantitative Bounds

### 1.1 From Disney Principled (2012/2015) to OpenPBR Surface (2024+)

Burley's original Disney Principled BRDF popularized artist-friendly orthogonal sliders (`Base Color`, `Metallic`, `Roughness`, `Clearcoat`, `Sheen`), but **added lobes rather than physically layering them** — allowing stacks (e.g., clearcoat over bright base) to violate energy conservation (`albedo > 1.0`), relying on single-scatter GGX that darkened rough metals, and using a diffuse approximation for subsurface scattering.

Blender 4.0+ / 5.x's **Principled BSDF v2** adopts the Academy Software Foundation's **OpenPBR Surface** architecture:
- **Energy-conserving physical stack** (bottom-to-top):
  1. **Base Substrate:** Mix between opaque **Conductor (Metal)**, **Dielectric Diffuse** (Lambert or Cycles Oren-Nayar via `Diffuse Roughness`), **Subsurface Scattering** (Random Walk / Skin / Burley), and **Dielectric Transmission** (refraction + optional chromatic dispersion).
  2. **Dielectric Specular Interface:** Multi-scatter GGX (`MULTI_GGX`, Kulla-Conty energy compensation) with physical Fresnel derived from `IOR` + optional `Anisotropic` stretch + `Specular IOR Level` & `Specular Tint` (which acts as the **F82 grazing edge tint** for metals!).
  3. **Thin Film Interference Layer (Cycles-only):** Belcour & Barla (2017) Airy-summation spectral approximation sitting on top of metal, dielectric specular, and transmission.
  4. **Emission Layer:** Emits light **beneath** Coat and Sheen so emissive displays/lamps realistically pick up glass reflections and surface dust.
  5. **Glossy Coat Layer:** Dedicated dielectric GGX lobe (`Coat Weight`, `Coat Roughness`, `Coat IOR`, `Coat Tint` with path-length absorption at grazing angles, independent `Coat Normal`).
  6. **Sheen (Fuzz) Layer:** Estevez & Kulla (2017) **Charlie / Microfiber** inverted-Gaussian microfacet lobe sitting on top of all other layers, energy-balanced via precomputed directional albedo LUTs (`base *= 1 - max(sheenColor) * E_sheen`).

### 1.2 Linear Working Space & sRGB-to-Linear Pitfall

In Blender 5.3.1, `bpy.data.colorspace.working_space` defaults to **`'Linear Rec.709'`** (with `'Linear Rec.2020'` and `'ACEScg'` also available), and `scene.view_settings.view_transform` defaults to **`'AgX'`** (`Khronos PBR Neutral`, `Filmic`, and `Standard` also verified present).

**Critical Python authoring rule:**
- Every `NodeSocketColor` (`Base Color`, `Specular Tint`, `Coat Tint`, `Sheen Tint`, `Emission Color`) in `bpy` expects **Linear Rec.709 RGB** values, **NOT** sRGB values!
- Passing sRGB values directly into `bsdf.inputs['Base Color'].default_value` makes materials dramatically too bright and washed out (e.g., sRGB `0.5` is `0.214` linear; physical 18% middle gray is `0.18` linear = `0.461` sRGB).
- Exact IEC 61966-2-1 sRGB → Linear conversion for `_compat.py`:
  ```python
  def srgb_to_linear_channel(c: float) -> float:
      return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

  def srgb_to_linear(rgb: tuple[float, float, float]) -> tuple[float, float, float, float]:
      return (*(srgb_to_linear_channel(c) for c in rgb), 1.0)
  ```
- Rec.709 linear luminance for albedo auditing:
  $$Y = 0.2126\,R_{\text{lin}} + 0.7152\,G_{\text{lin}} + 0.0722\,B_{\text{lin}}$$

### 1.3 Physically Valid Linear Albedo Reflectance Ranges

#### Opaque Dielectrics (`Metallic = 0.0`, `Transmission Weight = 0.0`)

Real-world opaque dielectrics almost never drop below `0.02` or exceed `0.85` linear reflectance (verified against `physicallybased.info` v2.2 measured spectrophotometry):

| Reflectance Band | Linear Rec.709 Range | Approx. sRGB Range | Measured Physical Examples (`physicallybased.info` v2.2) |
| :--- | :--- | :--- | :--- |
| **Illegal / Non-Physical Black** | `< 0.015` | `< 0.12` | Only lab metamaterials: MIT Black (`0.00005`), Musou Black (`0.006`). Crushes GI bounce and looks like a shading hole. |
| **Real-World Dielectric Darks** | **`0.02 – 0.05`** | `0.15 – 0.25` | Charcoal (`0.020`), Tire Rubber (`0.023`), Blackboard (`0.039`), Fresh Asphalt (`0.043, 0.041, 0.040`), Black Toner (`0.050`). |
| **Dark Organics / Pigments** | `0.05 – 0.18` | `0.25 – 0.46` | Grass (`0.105, 0.133, 0.041`), Dark Walnut Wood (`0.08–0.14`), Skin VI (`0.090, 0.050, 0.020`), 18% Gray Card (`0.180`). |
| **Mid-Tone Minerals / Clay** | `0.18 – 0.55` | `0.46 – 0.77` | Brick (`0.262, 0.095, 0.061`), Clay (`0.256, 0.118, 0.091`), Terracotta (`0.555, 0.212, 0.110`), Concrete (`0.510`), Sand (`0.440, 0.386, 0.231`). |
| **Bright Dielectrics / Whites** | **`0.65 – 0.85`** | `0.82 – 0.93` | Porcelain (`0.745, 0.745, 0.723`), White Marble (`0.830, 0.791, 0.753`), Office Paper (`0.794, 0.834, 0.884`), Fresh Snow (`0.850`), Matte White Plaster (`0.78–0.84`). |
| **Illegal Opaque White** | **`> 0.85`** (hard gate `> 0.90`) | `> 0.93` | Only lab Spectralon (`0.99`). Values `> 0.85` on opaque walls/props cause runaway multi-bounce GI, elevated firefly noise, and chalky flat highlights under AgX. |

> **Exception for Transmissive Dielectrics (`Transmission Weight > 0.5`):** For clear glass, water, ice, quartz, and diamond, `Base Color` specifies **surface/volume transmittance**, not diffuse albedo — linear values of `0.97–1.00` (e.g., Soda-lime glass `(0.984, 0.995, 0.995)`, Water `(0.969, 0.996, 0.997)`, Diamond `(1.0, 1.0, 1.0)`) are physically valid and expected.

#### Conductors / Metals (`Metallic = 1.0`)

Metals have **zero diffuse reflectance**; `Base Color` directly specifies normal-incidence Fresnel reflectance $F_0$ (linear Rec.709), while `Specular Tint` specifies the **F82 grazing-angle edge tint** (Kutz/Gulbrandsen conductor model in OpenPBR/Blender 4.0+). Notice that **dielectric `IOR` has no effect on a pure metal** (`Metallic = 1.0`).

Verified conductor values from `physicallybased.info` v2.2 (derived from Polyanskiy `refractiveindex.info` complex IOR $n, k$):

| Metal | Linear RGB `Base Color` ($F_0$) | Linear RGB `Specular Tint` ($F_{82}$ Edge Tint) | Complex IOR $n$ (`ShaderNodeBsdfMetallic`) | Complex IOR $k$ (`ShaderNodeBsdfMetallic`) | Production Authoring Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Gold (Au)** | `(1.000, 0.773, 0.307)` *(raw `1.059` clamped)* | `(0.971, 1.000, 0.994)` *(raw `1.018`)* | `(0.143, 0.375, 1.442)` | `(3.983, 2.386, 1.603)` | Clamping R `1.059 -> 1.000` avoids >1 energy gain in `Principled BSDF`; use `ShaderNodeBsdfMetallic` (`PHYSICAL_CONDUCTOR`) for exact spectral hero jewelry. |
| **Brass (CuZn)** | `(0.910, 0.778, 0.423)` | `(0.952, 0.979, 1.000)` *(raw `1.021`)* | — | — | For **aged/patinated brass**, drop $F_0$ to `(0.68, 0.54, 0.28)` with roughness `0.28–0.52` and cavity darkening. |
| **Copper (Cu)** | `(0.932, 0.623, 0.522)` | `(0.982, 0.947, 0.945)` | `(0.271, 0.677, 1.316)` | `(3.609, 2.625, 2.292)` | Strong red-orange normal reflection shifting pale salmon-white at grazing angles (`F82`). |
| **Aluminum (Al)** | `(0.916, 0.923, 0.924)` | `(0.910, 0.936, 0.959)` | `(0.729, 0.588, 0.784)` | `(6.460, 5.196, 4.377)` | Very bright, neutral-cool; anodized aluminum drops `Base Color` to dyed values (e.g., charcoal `(0.05, 0.05, 0.05)` or slate `(0.38, 0.41, 0.45)`) while keeping cool bright `F82`. |
| **Stainless Steel** | `(0.669, 0.639, 0.598)` | `(0.789, 0.823, 0.870)` | — | — | Noticeably warmer and darker than aluminum/silver; cool blue-shifted `F82` edge tint gives authentic steel rim sheen! |
| **Iron (Fe)** | `(0.530, 0.513, 0.494)` | `(0.765, 0.767, 0.802)` | — | — | Darker raw structural steel; raw cast iron with oxide scale drops to `~0.027` (`Metallic` blended with matte oxide). |
| **Chromium (Cr)** | `(0.654, 0.685, 0.701)` | `(0.688, 0.728, 0.798)` | — | — | Darker $F_0$ than artists assume (`~0.68`, not `0.95`!); looks bright because mirror roughness (`0.02–0.05`) reflects bright HDRI/studio softboxes cleanly. |
| **Silver (Ag)** | `(0.991, 0.985, 0.974)` | `(0.994, 0.995, 0.998)` | — | — | Highest visible reflectance of any common metal; very slightly warm. |
| **Titanium (Ti)** | `(0.441, 0.400, 0.361)` | `(0.865, 0.906, 0.946)` | — | — | Dark warm pewter head-on with dramatic bright cool grazing edges (`F82` nearly 2× brighter than $F_0$). |

**Binary Metallic Discipline:** Keep `Metallic` strictly `0.0` (dielectric) or `1.0` (conductor). Intermediate values (`0.15–0.85`) are physically invalid for uniform surfaces and create muddy, plastic-metal ambiguity. The **only** valid uses of fractional `Metallic` are:
1. Soft anti-aliased **mask transitions** between bare metal and rust/paint/dust/patina.
2. **Metallic-flake automotive basecoats** (`Metallic = 0.65–0.85`) sitting strictly **underneath** a full dielectric `Coat Weight = 1.0` layer (simulating suspended aluminum flakes inside pigmented resin).

---

### 1.4 Roughness Contrast Discipline (Eliminating the "Cheap CG Plastic" Look)

**Why uniform `0.4–0.6` looks fake:**
The human visual system classifies material identity primarily from **specular lobe sharpness**, **Fresnel contrast**, and **micro-scale breakup** — more than from base color. Blender's default `Principled BSDF` sets `Roughness = 0.5` on every new material. When an agent leaves scene materials clustered in `0.35–0.60` with flat scalar values, wood, plaster, plastic, stone, metal, and cloth all produce identical broad, soft, soapy highlights — the unmistakable signature of amateur CG.

**Real-World Roughness Spectrum (Perceptual GGX `Roughness`, where $\alpha = R^2$):**

| Roughness Band | Visual Specular Behavior | Real-World Material Classes |
| :--- | :--- | :--- |
| **`0.00 – 0.04`** | Razor-sharp mirror reflections, crisp caustic/HDRI reflections | Clear water (`0.00–0.02`), polished glass/crystal (`0.00–0.03`), wet puddles (`0.02–0.05`), mirror chrome (`0.02–0.05`), automotive clearcoat (`0.02–0.06`). |
| **`0.05 – 0.15`** | Tight glossy highlights with soft micro-orange-peel or polish haze | Glazed porcelain/ceramic (`0.05–0.12`), lacquered walnut (`0.08–0.16`), polished marble/obsidian (`0.06–0.14`), polished gold/silver (`0.04–0.12`). |
| **`0.15 – 0.35`** | Defined satin sheen; ideal zone for machined/brushed conductors | Brushed steel (`0.18–0.32`), anodized aluminum (`0.22–0.36`), frosted/etched glass (`0.18–0.35`), aged brass (`0.24–0.42`), satin-varnished wood (`0.20–0.35`). |
| **`0.35 – 0.55`** | Broad soft specular; organic oils & weathered coatings | Human skin (`0.35–0.48`, oilier T-zone `0.28`, dry cheek `0.50`), worn leather (`0.40–0.58`), matte-satin wall paint (`0.40–0.55`), beeswax (`0.32–0.45`). |
| **`0.55 – 0.78`** | Muted low-contrast specular; porous & elastomeric solids | Matte EPDM/tire rubber (`0.58–0.75`), unfinished walnut wood (`0.55–0.72`), honed travertine (`0.55–0.78`), dry concrete (`0.65–0.85`). |
| **`0.78 – 0.95`** | Almost pure diffuse / velvety grazing scatter (pair with `Diffuse Roughness` + `Sheen`) | Matte lime plaster (`0.82–0.92`), raw terracotta (`0.80–0.92`), raw linen/cotton (`0.82–0.94`), velvet (`0.75–0.90` base + Sheen), dry asphalt (`0.78–0.92`). |

**Mandatory Production Rules:**
1. **Scene-Wide Dynamic Range Gate (`SPEC.md` `audit_materials`):** Every complete hero scene should span **`min_roughness <= 0.08`** (at least one crisp specular anchor: glass, wet accent, glazed ceramic, clearcoat, or polished metal) AND **`max_roughness >= 0.80`** (at least one true matte anchor: plaster, stone, linen, matte rubber, or terracotta).
2. **Never ship flat scalar roughness on hero assets:** Even "uniform" factory finishes have subtle micro-variation ($\pm 0.03$ to $\pm 0.08$) from fingerprints, dust, wear, or machining. Drive `Roughness` through a `Map Range` (or `ColorRamp`) fed by multi-scale procedural noise / AO / curvature so the roughness range stays tightly calibrated to the material's physical `[min, max]` band.
3. **Keep `distribution = 'MULTI_GGX'` always:** Single-scatter `'GGX'` loses up to 30–40% energy at high roughness (`> 0.5`), turning rough metals muddy dark. Blender 5.3.1 defaults to `'MULTI_GGX'` (Kulla-Conty multiple-scattering compensation); never downgrade it.
4. **Use `Diffuse Roughness` (`0.4–0.9`, Cycles-only) on mineral/matte dielectrics:** Activates energy-conserving Oren-Nayar rough diffuse on matte plaster, travertine, terracotta, clay, and raw cloth, flattening the Lambertian terminator falloff for authentic chalky/powdery realism.

---

### 1.5 OpenPBR Layering Craft in Blender 5.3.1

#### A. Coat Layer (`Coat Weight`, `Coat Roughness`, `Coat IOR`, `Coat Tint`, `Coat Normal`)
- **Physics:** Thin transparent dielectric slab stacked *above* base diffuse/metal/specular/thin-film/emission. Attenuates the base by $(1 - F_{\text{coat}})$ and applies Beer-Lambert grazing absorption via `Coat Tint` scaled by `Coat IOR`.
- **Dual-Normal Rule (Crucial!):** Never blindly connect the base `Normal` map into `Coat Normal`. On **lacquered wood**, **glazed ceramic**, **carbon fiber**, and **metallic-flake car paint**, the underlying surface has pores/weave/flakes (`Normal`) while the clearcoat top surface is smooth (`Coat Normal` left unconnected, or driven by an ultra-subtle macro orange-peel bump `Distance = 0.0002`, `Strength = 0.04`).
- **Typical Calibration:**
  - **Automotive clearcoat:** `Coat Weight = 1.0`, `Coat Roughness = 0.03–0.06`, `Coat IOR = 1.55`, base `Metallic = 0.75–0.85`, base `Roughness = 0.28–0.40`.
  - **Glazed ceramic / porcelain:** `Coat Weight = 1.0`, `Coat Roughness = 0.04–0.10`, `Coat IOR = 1.52`, subtle base speckle/clay variation underneath.
  - **Lacquered / varnished walnut:** `Coat Weight = 0.85–1.0`, `Coat Roughness = 0.08–0.16`, `Coat IOR = 1.50`, `Coat Tint = (1.0, 0.96, 0.88)` for warm amber varnish depth.
  - **Wet surface film (wet stone / obsidian):** `Coat Weight = 0.8–1.0` driven by puddle mask, `Coat Roughness = 0.02–0.05`, **`Coat IOR = 1.333`** (water!), while darkening the underlying wet porous base albedo by `0.45–0.65×` (total internal reflection traps light in wet pores).

#### B. Sheen Layer (`Sheen Weight`, `Sheen Roughness`, `Sheen Tint`) — Charlie / Microfiber
- **Physics:** Estevez & Kulla (2017) Charlie inverted-Gaussian microfacet distribution $D(\mathbf{h}) = \frac{(2 + 1/\alpha)\sin(\theta_h)^{1/\alpha}}{2\pi}$ peaking at grazing angles where fibers stand up from the surface, energy-balanced against the base via LUT.
- **Blender 5.3.1 Specific:** `Principled BSDF` **always** uses the `MICROFIBER` (Charlie) distribution; there is no `sheen_distribution` toggle on `Principled BSDF`. (Only standalone `ShaderNodeBsdfSheen` offers `'MICROFIBER'` vs `'ASHIKHMIN'`.)
- **Typical Calibration:**
  - **Velvet:** Dark saturated base (`Y ~ 0.03–0.08`), `Roughness = 0.78–0.88`, `Sheen Weight = 1.0`, `Sheen Roughness = 0.25–0.42` (tight luminous rim), `Sheen Tint` brighter and slightly desaturated/shifted version of base color.
  - **Woven linen / cotton:** `Roughness = 0.82–0.92`, `Diffuse Roughness = 0.6`, `Sheen Weight = 0.45–0.65`, `Sheen Roughness = 0.55–0.75`, `Sheen Tint` warm off-white `(0.95, 0.93, 0.88)`.
  - **Micro-dust on dark props / furniture:** `Sheen Weight = 0.15–0.35` (optionally masked by `Normal.z` upward-facing factor), `Sheen Roughness = 0.65–0.85`, `Sheen Tint = (0.75, 0.73, 0.70)`.

#### C. Subsurface Scattering (`subsurface_method`, `Weight`, `Radius`, `Scale`, `IOR`, `Anisotropy`)
- **Blender 5.3.1 Method Choice:**
  - `'RANDOM_WALK'` *(default, Cycles-only)*: True volumetric random-walk scattering inside closed manifold meshes. Use for **wax, jade, marble, milk, soap, gummy/organic foods**. Requires **closed watertight geometry** with outward normals and **applied scale** (`(1, 1, 1)`).
  - `'RANDOM_WALK_SKIN'` *(Cycles-only)*: Specialized skin random walk that auto-adjusts radius to preserve fine pore/albedo texture detail and **unlocks the `Subsurface IOR` socket** (default `1.4`). Always pair with `Subsurface Anisotropy = 0.8` (measured human skin forward-scattering phase!).
  - `'BURLEY'` *(Cycles & EEVEE)*: Christensen-Burley normalized diffusion profile. Faster convergence and works in EEVEE, but less accurate on thin curved silhouettes (ears, noses, thin jade rims).
  - `'RANDOM_WALK_LEGACY'`: Deprecated; scheduled for removal — never use in new shaders.
- **Units & Scale (`Subsurface Scale` default = `0.005` m = 5 mm):**
  Effective per-channel mean free path (meters) = `Subsurface Scale * Subsurface Radius (R, G, B)`.
  - **Human Skin (`RANDOM_WALK_SKIN`):** `Weight = 1.0`, `Scale = 0.005–0.010` m, `Radius = (0.482, 0.169, 0.109)` (Fitzpatrick I–III) or `(0.367, 0.137, 0.068)` (IV–VI), `Subsurface IOR = 1.4`, `Subsurface Anisotropy = 0.8`.
  - **Beeswax / Candle Wax (`RANDOM_WALK`):** `Weight = 1.0`, `Scale = 0.012–0.020` m, `Radius = (1.0, 0.55, 0.18)`, `IOR = 1.44`, `Anisotropy = 0.3`.
  - **Nephrite / Imperial Jade (`RANDOM_WALK`):** `Weight = 0.85–1.0`, `Scale = 0.015–0.025` m, `Radius = (0.22, 0.85, 0.35)`, `IOR = 1.66`, `Anisotropy = 0.2`.
  - **Whole Milk (`RANDOM_WALK`):** `Weight = 1.0`, `Scale = 0.015` m, `Radius = (1.842, 1.044, 0.350)` (`physicallybased.info`), `IOR = 1.348`, `Roughness = 0.04`.
  - **White Marble (`RANDOM_WALK`):** `Weight = 0.35–0.60`, `Scale = 0.008–0.015` m, `Radius = (0.851, 0.557, 0.395)` (`physicallybased.info`), `IOR = 1.50`.
  - **Thin Foliage / Leaves:** Prefer **`Thin Wall = True`** + `Subsurface Weight = 0.45–0.65` (Blender 5.2+/5.3 thin-walled translucent slab mode — skips volumetric Radius/Scale completely and avoids Solidify overhead!).

#### D. Transmission, Native Chromatic Dispersion & `Thin Wall` Mode
- **Solid Glass / Liquids (`Thin Wall = False`):**
  - Requires closed geometry with real thickness (or liquid volume intersecting container slightly to eliminate air-gap total internal reflection artifacts).
  - `Transmission Weight = 1.0`, `Roughness = 0.00–0.03` (clear) or `0.18–0.35` (frosted), `Base Color = (0.98, 0.995, 0.995)` for soda-lime glass (real float glass absorbs slightly in red → subtle green edge tint; for physically accurate thick colored glass, keep `Base Color = (1, 1, 1)` and attach a `ShaderNodeVolumeAbsorption` to `Material Output > Volume`).
- **Native Chromatic Dispersion (Blender 5.x, Cycles-only):**
  - Driven by `Transmission Dispersion Scale` (`0.0–1.0`) and `Transmission Dispersion Abbe Number` ($V_d$).
  - Dispersion strength $\propto \frac{\text{Dispersion Scale}}{\text{Abbe Number}}$ — **lower Abbe number = stronger rainbow prism splitting**.
  - Verified optical Abbe numbers $V_d$ & IORs:
    | Optical Material | IOR ($n_d$) | Abbe Number ($V_d$) | Recommended `Dispersion Scale` |
    | :--- | :---: | :---: | :---: |
    | **Water** | `1.3325` | `55.7` | `0.0–0.5` (subtle) |
    | **Quartz / Rock Crystal** | `1.544` | `67.8` | `0.5–1.0` |
    | **Crown / Soda-Lime Glass** | `1.520` | `58.6` | `0.5–1.0` |
    | **Borosilicate (Pyrex / BK7)** | `1.517` | `64.2` | `0.5–1.0` |
    | **Heavy Flint / Lead Crystal** | `1.62–1.72` | `30.0–36.0` | `1.0` (strong prismatic fire) |
    | **Cubic Zirconia** | `2.150` | `33.0` | `1.0` |
    | **Diamond** | `2.417` | `55.3` *(high $n_d$ makes fire strong despite $V_d=55$)* | `1.0` |
    | **Artistic / Stylized Crystal** | `1.55–1.80` | `15.0–25.0` *(Blender default = `20.0`)* | `1.0` |
  - **Sampling warning (Blender 5.3 Manual):** Dispersion randomly samples visible wavelengths per path; increase Cycles samples (`>= 128–256`) and keep `Indirect Light Clamping` high (or `0.0` / `>= 10.0`) to prevent RGB color fireflies.
- **`Thin Wall` Mode (`Thin Wall = True`, New in Blender 5.2+/5.3):**
  - Models a zero-thickness mirrored dielectric slab — rays pass straight through without volumetric bending or solid-object lensing.
  - Ideal for **single-plane architectural window glass**, **soap bubbles**, **leaves**, **lamp shades**, and **paper**.
  - **Important caveats:** (1) `Subsurface Method`, `Subsurface Radius`, and `Subsurface Scale` are ignored when `Thin Wall = True` (subsurface behaves as thin-sheet diffuse translucency). (2) In **EEVEE**, pair with `mat.thickness_mode = 'SLAB'`, `mat.use_raytrace_refraction = True`, and a `Thickness = 0` Material Output input.

#### E. Thin Film Interference (`Thin Film Thickness`, `Thin Film IOR`) — Cycles-Only
- **Physics:** Belcour & Barla (2017) spectral Airy interference across a thin dielectric coating of thickness $d$ (nanometers) and refractive index $n_{\text{film}}$ with optical path difference $2\,n_{\text{film}}\,d\cos\theta_t$.
- **Blender 5.3.1 Units (Empirically Verified):** `Thin Film Thickness` uses `NodeSocketFloatWavelength` with metric unit **nanometers (`nm`)** (`bpy.utils.units.to_string('METRIC', 'WAVELENGTH', 400.0) == '400 nm'`). Value `0.0` disables the simulation. Interference is strongest in **`100 – 1000 nm`** (visible spectrum is `380–750 nm`; above `~1500 nm`, spectral oscillations average out to neutral white).
- **Degeneracy Trap:** If `Thin Film IOR == 1.0` OR `Thin Film IOR == IOR` (base IOR), optical contrast vanishes and the iridescence disappears completely!
- **Calibrated Presets:**
  - **Soap Bubble:** `Thin Wall = True`, `Transmission Weight = 1.0`, `Roughness = 0.0`, `IOR = 1.01` (or `1.333` with `Thin Wall`), `Thin Film Thickness` driven by animated smooth 3D Noise mapped to **`220 – 680 nm`**, `Thin Film IOR = 1.333`.
  - **Heat-Tempered Steel / Titanium Oxide:** `Metallic = 1.0`, `Roughness = 0.12–0.22`, `Thin Film Thickness` mapped by gradient/noise across **`180 – 520 nm`** (straw `~180 nm` → purple `~280 nm` → blue `~350 nm` → teal `~450 nm`), `Thin Film IOR = 2.2–2.5` (iron/titanium oxide).
  - **Oil Slick on Wet Asphalt / Water:** `Thin Film Thickness = 300 – 850 nm` (swirled noise), `Thin Film IOR = 1.47–1.50` over water (`IOR = 1.333`).
  - **Camera Lens Anti-Reflective Coating:** `Thin Film Thickness = 100 – 130 nm` (quarter-wave green cancellation → magenta/emerald reflection tint), `Thin Film IOR = 1.38` ($\text{MgF}_2$) on `IOR = 1.52` glass.

#### F. Anisotropic GGX & Tangent Control (`Anisotropic`, `Anisotropic Rotation`, `Tangent`) — Cycles-Only
- **Physics:** Splits isotropic roughness $\alpha = R^2$ into $\alpha_x = \alpha / \text{aspect}$ and $\alpha_y = \alpha \cdot \text{aspect}$ with $\text{aspect} = \sqrt{1 - 0.9 \cdot \text{Anisotropic}}$ (Burley 2012; anisotropic Smith masking Heitz 2014). Stretches specular highlights perpendicular to micro-groove direction.
- **Blender 5.3.1 Specifics:**
  - `Anisotropic`: Positive values elongate highlights along the tangent; negative values elongate perpendicular to it. Typical brushed metal range: `0.55 – 0.85`.
  - `Anisotropic Rotation`: `0.0 – 1.0` = full `360°` turn (`0.25` = `90°`). Note Blender's manual warning: Principled BSDF's elongation is rotated `90°` (`+0.25`) relative to legacy `Glossy BSDF`.
  - **`ShaderNodeTangent` Setup:**
    - **Turned / lathed / circular-brushed cookware, dials, watch bezels:** `Tangent` node with `direction_type = 'RADIAL'`, `axis = 'Z'` (object local spin axis) — produces seamless radial anisotropic bowtie reflections with **zero UV seam discontinuities**!
    - **Linear brushed panels / extruded rails:** `Tangent` node with `direction_type = 'UV_MAP'`, `uv_map = 'UVMap'` — requires clean non-twisted UV islands aligned with the brushing axis (TexelAtlas failure mode: UV seams create visible highlight kinks!).

---

## 2. Empirical Blender 5.3.1 Verification: Principled BSDF & Material API

All data below was extracted directly from `/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup` running **Blender 5.3.1 (`6dba84d904e6`)**.

### 2.1 `ShaderNodeBsdfPrincipled` Node Properties (Enums)

Only **two** node-level properties exist beyond base `ShaderNode`:

| Property Identifier | Type | Default | Valid Enum Identifiers | Notes |
| :--- | :---: | :---: | :--- | :--- |
| `distribution` | `ENUM` | `'MULTI_GGX'` | `'GGX'`, `'MULTI_GGX'` | Always keep `'MULTI_GGX'` (Kulla-Conty energy conservation). |
| `subsurface_method` | `ENUM` | `'RANDOM_WALK'` | `'BURLEY'`, `'RANDOM_WALK'`, `'RANDOM_WALK_SKIN'`, `'RANDOM_WALK_LEGACY'` | Setting `'RANDOM_WALK_SKIN'` is **required** to enable socket `12` (`Subsurface IOR`). `'RANDOM_WALK_LEGACY'` is deprecated. |

**Confirmed Absent on `ShaderNodeBsdfPrincipled`:**
- `sheen_distribution` **DOES NOT EXIST** on `ShaderNodeBsdfPrincipled`. (It exists only on standalone `ShaderNodeBsdfSheen` as `distribution` with enum `['ASHIKHMIN', 'MICROFIBER']`, default `'MICROFIBER'`.)

### 2.2 Complete `ShaderNodeBsdfPrincipled` Input Socket Table (All 34 Sockets: `00–33`)

> Output socket: `00 | name='BSDF' | identifier='BSDF' | type='SHADER'`

| Idx | Exact Socket Name & Identifier | `bl_idname` | Type / Unit | Verified 5.3.1 Default | Engine Support | Availability & Notes |
| :---: | :--- | :--- | :--- | :--- | :---: | :--- |
| `00` | `Base Color` | `NodeSocketColor` | `RGBA` (Linear Rec.709) | `(0.8, 0.8, 0.8, 1.0)` | Cycles + EEVEE | Diffuse albedo, metal $F_0$, SSS color, or transmission transmittance. |
| `01` | `Metallic` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.0` | Cycles + EEVEE | Binary `0.0` or `1.0` (fractional only at masks / flake car paint). |
| `02` | `Roughness` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.5` | Cycles + EEVEE | Microfacet GGX roughness ($\alpha = R^2$). Never leave flat `0.5`. |
| `03` | `IOR` | `NodeSocketFloat` | `VALUE` (`~1.0–4.0`) | `1.5` | Cycles + EEVEE | Dielectric Fresnel $F_0 = \left(\frac{n-1}{n+1}\right)^2$ & refraction. Ignored when `Metallic=1`. |
| `04` | `Alpha` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `1.0` | Cycles + EEVEE | Opacity cutout/blend. EEVEE uses `mat.surface_render_method` (`DITHERED`/`BLENDED`). |
| `05` | **`Thin Wall`** | `NodeSocketBool` | `BOOLEAN` | `False` | Cycles + EEVEE* | **New 5.x.** Zero-thickness mirrored slab (leaves, glass panes, bubbles). *EEVEE: set `thickness_mode='SLAB'`. |
| `06` | `Normal` | `NodeSocketVector` | `VECTOR` (`hide_value=True`) | `(0, 0, 0)` | Cycles + EEVEE | Base layer perturbed normal (from `Bump` / `Normal Map`). |
| `07` | `Weight` | `NodeSocketFloat` | `VALUE` | `0.0` | Internal | **`enabled=False`, `is_unavailable=True`**. Not accessible by name; leave untouched. |
| `08` | **`Diffuse Roughness`** | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.0` | **Cycles Only** | **New 5.x/4.3+.** `0.0` = Lambert; `> 0.0` = Oren-Nayar rough diffuse. |
| `09` | `Subsurface Weight` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.0` | Cycles + EEVEE | Blend diffuse → SSS (`0.0` or `1.0` recommended). |
| `10` | `Subsurface Radius` | `NodeSocketVector` | `VECTOR` (RGB weights) | `(1.0, 0.2, 0.1)` | Cycles + EEVEE | Per-channel RGB scatter distance ratios; ignored if `Thin Wall=True`. |
| `11` | `Subsurface Scale` | `NodeSocketFloatDistance` | `VALUE` (`LENGTH`, m) | **`0.005`** | Cycles + EEVEE | **Changed from `0.05` (4.x) to `0.005` m (5 mm)!** Multiplier on `Radius`. |
| `12` | **`Subsurface IOR`** | `NodeSocketFloatFactor` | `VALUE` (`1.0–2.0`) | `1.4` | **Cycles Only** | **GOTCHA: `enabled=False` (`KeyError` on name lookup!) unless `subsurface_method == 'RANDOM_WALK_SKIN'`.** |
| `13` | `Subsurface Anisotropy` | `NodeSocketFloatFactor` | `VALUE` `[-0.9..0.9]` | `0.0` | **Cycles Only** | Henyey-Greenstein phase directionality (`0.8` for human skin). |
| `14` | `Specular IOR Level` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.5` | Cycles + EEVEE | Modulates dielectric $F_0$ (`0.5` = exact IOR Fresnel; `0.0` = off; `1.0` = 2×). |
| `15` | `Specular Tint` | `NodeSocketColor` | `RGBA` (Linear Rec.709) | `(1.0, 1.0, 1.0, 1.0)` | Cycles + EEVEE | Keep white on dielectrics; acts as **F82 grazing edge tint** on metals (`Metallic=1`). |
| `16` | `Anisotropic` | `NodeSocketFloatFactor` | `VALUE` `[-1..1]` | `0.0` | **Cycles Only** | Elongates specular & transmission highlights along tangent. |
| `17` | `Anisotropic Rotation` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.0` | **Cycles Only** | `0..1` = `0°..360°` rotation of tangent frame (`+0.25` vs `Glossy BSDF`). |
| `18` | `Tangent` | `NodeSocketVector` | `VECTOR` (`hide_value=True`) | `(0, 0, 0)` | **Cycles Only** | Connect `ShaderNodeTangent` (`RADIAL` or `UV_MAP`). |
| `19` | `Transmission Weight` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.0` | Cycles + EEVEE* | Dielectric refraction (`1.0` glass/water). *EEVEE: set `mat.use_raytrace_refraction = True`. |
| `20` | **`Transmission Dispersion Scale`** | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.0` | **Cycles Only** | **New 5.x.** Linearly scales chromatic dispersion (`0.0` off, `1.0` full physical). |
| `21` | **`Transmission Dispersion Abbe Number`** | `NodeSocketFloat` | `VALUE` (`~10–100`) | `20.0` | **Cycles Only** | **New 5.x.** Optical Abbe number $V_d$ (lower = stronger rainbow spread). |
| `22` | `Coat Weight` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.0` | Cycles + EEVEE | Top clearcoat / glaze / wet-film layer intensity. |
| `23` | `Coat Roughness` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.03` | Cycles + EEVEE | Coat GGX roughness (`0.02–0.06` car paint/glaze; `0.08–0.16` satin varnish). |
| `24` | `Coat IOR` | `NodeSocketFloat` | `VALUE` (`1.0–2.5`) | `1.5` | Cycles + EEVEE | `1.5` lacquer/resin, `1.55` auto clearcoat, `1.333` water film. |
| `25` | `Coat Tint` | `NodeSocketColor` | `RGBA` (Linear Rec.709) | `(1.0, 1.0, 1.0, 1.0)` | Cycles + EEVEE | Coat volume absorption tint (deepens at grazing angles). |
| `26` | `Coat Normal` | `NodeSocketVector` | `VECTOR` (`hide_value=True`) | `(0, 0, 0)` | Cycles + EEVEE | Independent coat normal (keep smooth over textured base!). |
| `27` | `Sheen Weight` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.0` | Cycles + EEVEE | Topmost Charlie / Microfiber fuzz or dust layer. |
| `28` | `Sheen Roughness` | `NodeSocketFloatFactor` | `VALUE` `[0..1]` | `0.5` | Cycles + EEVEE | Lower (`0.25–0.4`) = bright velvet rim; higher (`0.6–0.85`) = broad dust/linen scatter. |
| `29` | `Sheen Tint` | `NodeSocketColor` | `RGBA` (Linear Rec.709) | `(1.0, 1.0, 1.0, 1.0)` | Cycles + EEVEE | Tint of microfiber reflections. |
| `30` | `Emission Color` | `NodeSocketColor` | `RGBA` (Linear Rec.709) | `(1.0, 1.0, 1.0, 1.0)` | Cycles + EEVEE | Emits **beneath** Coat and Sheen layers. |
| `31` | `Emission Strength` | `NodeSocketFloat` | `VALUE` (`>= 0.0`) | `0.0` | Cycles + EEVEE | Radiance multiplier (`1.0` = unlit albedo match; `> 1.0` HDR emitter). |
| `32` | **`Thin Film Thickness`** | `NodeSocketFloatWavelength` | `VALUE` (`WAVELENGTH`, **nm**) | `0.0` | **Cycles Only** | Film thickness in **nanometers** (`0` = off; active range `100–1000 nm`). |
| `33` | **`Thin Film IOR`** | `NodeSocketFloat` | `VALUE` (`1.0–3.0`) | `1.33` | **Cycles Only** | Film refractive index (`1.33` water/soap, `1.48` oil, `2.2–2.5` metal oxide). |

> **No Automatic Clamping in Python:** Empirically verified on Blender 5.3.1: assigning `-10.0` or `1000000.0` to `Roughness`, `IOR`, `Thin Film Thickness`, `Coat Weight`, etc. stores the unclamped float without raising an error. `materials.py` MUST validate and clamp every input before writing to sockets.

### 2.3 `Material.use_nodes` Deprecation & Other Blender 5.3.1 Material API Changes

Empirically verified via `warnings.catch_warnings(record=True)` on Blender 5.3.1:
- **Accessing `mat.node_tree` directly on a new material:** `mat.node_tree` is **already initialized** (`ShaderNodeTree` containing `Principled BSDF` linked to `Material Output`) and emits **0 warnings**.
- **Reading OR writing `mat.use_nodes`:** Immediately emits:
  ```text
  DeprecationWarning: 'Material.use_nodes' is expected to be removed in Blender 6.0
  ```
- **Writing `mat.use_nodes = False`:** Emits the deprecation warning AND leaves `mat.use_nodes == True` and `mat.node_tree` intact (no-op).
- **Other Material & Companion Node changes verified in 5.3.1:**
  - `Material.shadow_method`: **REMOVED** (does not exist).
  - `Material.surface_render_method`: `'DITHERED'` (default) | `'BLENDED'` (replaces legacy `blend_method` for EEVEE alpha).
  - `Material.use_raytrace_refraction`: `False` (default) — set `True` for EEVEE transmissive glass/water (replaces legacy `use_screen_refraction`).
  - `Material.thickness_mode`: `'SPHERE'` (default) | `'SLAB'` — set `'SLAB'` for EEVEE `Thin Wall` materials.
  - `Material.displacement_method`: `'BUMP'` (default) | `'DISPLACEMENT'` | `'BOTH'`.
  - `ShaderNodeBump`: `Distance` default is now **`0.001` m (1 mm)** (was `1.0` m in legacy Blender — prevents wild normal distortion!) and adds `Filter Width` (`0.1`).
  - `ShaderNodeNormalMap`: Adds `convention` enum (`'OPENGL'` default | `'DIRECTX'`) and `base` enum (`'DISPLACED'` default | `'ORIGINAL'`).
  - `ShaderNodeBsdfMetallic`: Available for high-precision complex-IOR conductors (`fresnel_type = 'F82' | 'PHYSICAL_CONDUCTOR'`, with `IOR` & `Extinction` RGB vectors + `Thin Film` sockets).
  - Render Engine Enum: `'BLENDER_EEVEE'` (5.x, replaces `'BLENDER_EEVEE_NEXT'` from 4.2–4.5) and `'CYCLES'`.

### 2.4 Verified `_compat.py` Implementation Patterns (Blender 4.2–5.3+ Safe)

```python
import bpy

def ensure_material_nodes(mat: bpy.types.Material) -> bpy.types.NodeTree:
    """Return mat.node_tree without triggering Blender 5.3 Material.use_nodes DeprecationWarning."""
    if mat.node_tree is not None:
        return mat.node_tree
    # Blender 4.x fallback where new materials may start with use_nodes=False
    if hasattr(mat, "use_nodes"):
        mat.use_nodes = True
    return mat.node_tree


def set_bsdf_input(bsdf: bpy.types.ShaderNodeBsdfPrincipled, name: str, value) -> bool:
    """Safely assign a Principled BSDF socket across Blender 4.x/5.x, handling disabled sockets."""
    # Note: In Blender 5.3.1, disabled sockets (e.g. 'Subsurface IOR' when
    # subsurface_method != 'RANDOM_WALK_SKIN') are hidden from `name in bsdf.inputs`!
    if name in bsdf.inputs:
        sock = bsdf.inputs[name]
        if sock.enabled:
            sock.default_value = value
            return True
    # Fallback scan by identifier/name if socket is disabled or renamed across 4.x/5.x
    aliases = {
        "Subsurface Weight": ("Subsurface",),
        "Specular IOR Level": ("Specular",),
        "Transmission Weight": ("Transmission",),
        "Coat Weight": ("Coat", "Clearcoat"),
        "Coat Roughness": ("Clearcoat Roughness",),
        "Sheen Weight": ("Sheen",),
    }
    for alt in aliases.get(name, ()):
        if alt in bsdf.inputs and bsdf.inputs[alt].enabled:
            bsdf.inputs[alt].default_value = value
            return True
    return False
```

> **Ordering rule in `materials.py`:** ALWAYS apply node properties (`bsdf.distribution`, `bsdf.subsurface_method`) **BEFORE** iterating over socket defaults so `Subsurface IOR` is enabled prior to assignment!

---

## 3. Verified Production Material Calibration Table (24 Presets)

All **18 core presets required by `SPEC.md`** (`#01–#18`) plus **6 specialist reference presets** (`#19–#24`, covering classic metals, velvet, wax/jade SSS, thin-film iridescence, and thin-wall foliage) are calibrated below in **Linear Rec.709 RGB** with physically verified reflectance, roughness variation bands `[min, max]`, IOR, F82 edge tints, and Blender 5.3.1 OpenPBR sockets.

### 3.1 Core `SPEC.md` Library (`#01–#18`)

| # | Preset Key | Class | Linear RGB `Base Color` | `M` | `Roughness` Base `[min–max]` | `Diff R` | `IOR` | Key OpenPBR Layer Parameters (`Principled BSDF` 5.3.1) |
| :-: | :--- | :--- | :--- | :-: | :--- | :-: | :-: | :--- |
| 01 | `brushed_steel` | Metal | `(0.669, 0.639, 0.598)` | `1.0` | `0.24` `[0.18–0.32]` | `0.0` | — | `Specular Tint=(0.789, 0.823, 0.870)` (F82), `Anisotropic=0.72`, `Tangent=UV_MAP/RADIAL` |
| 02 | `anodized_aluminum` | Metal | `(0.360, 0.390, 0.430)` *(natural: `0.916,0.923,0.924`)* | `1.0` | `0.28` `[0.22–0.36]` | `0.0` | — | `Specular Tint=(0.910, 0.936, 0.959)` (Al F82), `Anisotropic=0.25`, `Coat Weight=0.15`, `Coat Roughness=0.25` (oxide seal) |
| 03 | `aged_brass` | Metal | `(0.760, 0.610, 0.310)` *(fresh: `0.910,0.778,0.423`)* | `1.0` | `0.34` `[0.24–0.48]` | `0.0` | — | `Specular Tint=(0.952, 0.979, 1.000)` (F82), `Anisotropic=0.30`; modulate patina cavities darker & rougher |
| 04 | `matte_plaster` | Dielectric | `(0.760, 0.742, 0.708)` | `0.0` | `0.88` `[0.82–0.94]` | `0.75` | `1.50` | Oren-Nayar `Diffuse Roughness=0.75`, `Specular IOR Level=0.35`, `Sheen Weight=0.12`, `Sheen Roughness=0.80` |
| 05 | `glazed_ceramic` | Coated Dielectric | `(0.725, 0.718, 0.695)` | `0.0` | `0.38` `[0.32–0.45]` | `0.20` | `1.50` | `Coat Weight=1.0`, `Coat Roughness=0.06` `[0.04–0.10]`, `Coat IOR=1.52`, unperturbed `Coat Normal` (subtle orange-peel) |
| 06 | `travertine` | Mineral Stone | `(0.585, 0.515, 0.415)` | `0.0` | `0.68` `[0.55–0.82]` | `0.55` | `1.52` | Oren-Nayar `Diffuse Roughness=0.55`, cavity pits darker `0.30×` & rougher (`0.88`), `Specular IOR Level=0.45` |
| 07 | `walnut_wood` | Coated Organic | `(0.135, 0.072, 0.038)` | `0.0` | `0.48` `[0.38–0.62]` | `0.25` | `1.50` | Satin lacquer: `Coat Weight=0.75`, `Coat Roughness=0.14` `[0.10–0.20]`, `Coat IOR=1.50`, `Coat Tint=(1.0, 0.96, 0.88)`; wood pores on base `Normal` only |
| 08 | `linen_fabric` | Cloth | `(0.640, 0.595, 0.525)` | `0.0` | `0.88` `[0.82–0.94]` | `0.65` | `1.48` | `Sheen Weight=0.55`, `Sheen Roughness=0.65`, `Sheen Tint=(0.94, 0.91, 0.86)`, `Specular IOR Level=0.25` |
| 09 | `clear_glass` | Transmissive | `(0.984, 0.995, 0.995)` | `0.0` | `0.015` `[0.005–0.03]` | `0.0` | `1.52` | `Transmission Weight=1.0`, `Transmission Dispersion Scale=0.35`, `Abbe=58.6`; set `Thin Wall=True` for single-plane windows |
| 10 | `frosted_glass` | Transmissive | `(0.955, 0.975, 0.975)` | `0.0` | `0.26` `[0.20–0.34]` | `0.0` | `1.52` | `Transmission Weight=1.0`, micro-sandblast roughness variation; EEVEE: `use_raytrace_refraction=True` |
| 11 | `obsidian_wet` | Wet Mineral | `(0.028, 0.029, 0.032)` | `0.0` | `0.18` `[0.06–0.30]` | `0.0` | `1.50` | `Coat Weight=0.95`, `Coat Roughness=0.03` `[0.02–0.06]`, **`Coat IOR=1.333`** (water film over dark volcanic glass) |
| 12 | `emissive_warm` | Emitter | `(0.050, 0.045, 0.040)` | `0.0` | `0.18` `[0.14–0.22]` | `0.0` | `1.50` | `Emission Color=(1.000, 0.560, 0.210)` (~2700 K tungsten), `Emission Strength=8.0`, `Coat Weight=0.8`, `Coat Roughness=0.05` (glass bulb envelope) |
| 13 | `emissive_cool` | Emitter | `(0.045, 0.050, 0.058)` | `0.0` | `0.15` `[0.12–0.20]` | `0.0` | `1.50` | `Emission Color=(0.680, 0.860, 1.000)` (~7000 K LED/display), `Emission Strength=6.0`, `Coat Weight=0.8`, `Coat Roughness=0.04` |
| 14 | `rubber_matte` | Elastomer | `(0.032, 0.032, 0.034)` | `0.0` | `0.68` `[0.58–0.78]` | `0.35` | `1.52` | `Specular IOR Level=0.45`, `Sheen Weight=0.15`, `Sheen Roughness=0.75`, `Sheen Tint=(0.55, 0.55, 0.58)` (fine dust bloom) |
| 15 | `car_paint` | Metallic Coat | `(0.340, 0.018, 0.022)` *(crimson flake)* | `0.75` | `0.32` `[0.28–0.38]` | `0.0` | `1.50` | `Specular Tint=(0.92, 0.22, 0.18)`, `Coat Weight=1.0`, `Coat Roughness=0.035` `[0.02–0.05]`, `Coat IOR=1.55`, smooth `Coat Normal` |
| 16 | `water_clear` | Liquid | `(0.969, 0.996, 0.997)` | `0.0` | `0.01` `[0.00–0.02]` | `0.0` | `1.3325` | `Transmission Weight=1.0`, `Dispersion Scale=0.20`, `Abbe=55.7`; add subtle `Volume Absorption` for deep pools/oceans |
| 17 | `skin_sss` | Organic SSS | `(0.623, 0.433, 0.343)` *(Fitzpatrick III)* | `0.0` | `0.42` `[0.32–0.50]` | `0.10` | `1.40` | **`subsurface_method='RANDOM_WALK_SKIN'`**, `Subsurface Weight=1.0`, `Scale=0.005`, `Radius=(0.482, 0.169, 0.109)`, `Subsurface IOR=1.40`, `Anisotropy=0.80`, `Coat Weight=0.12` (sebum), `Coat Roughness=0.28`, `Sheen Weight=0.18`, `Sheen Roughness=0.65` (peach fuzz) |
| 18 | `crystal_dispersive` | Optical Crystal | `(0.995, 0.998, 1.000)` | `0.0` | `0.008` `[0.00–0.02]` | `0.0` | `1.65` | `Transmission Weight=1.0`, **`Transmission Dispersion Scale=1.0`**, **`Abbe Number=34.0`** (lead crystal; use `IOR=2.417, Abbe=55.3` for diamond) |

### 3.2 Specialist Reference Presets (`#19–#24`)

| # | Preset Key | Class | Linear RGB `Base Color` | `M` | `Roughness` Base `[min–max]` | `Diff R` | `IOR` | Key OpenPBR Layer Parameters (`Principled BSDF` 5.3.1) |
| :-: | :--- | :--- | :--- | :-: | :--- | :-: | :-: | :--- |
| 19 | `polished_gold` | Metal | `(1.000, 0.773, 0.307)` | `1.0` | `0.08` `[0.04–0.14]` | `0.0` | — | `Specular Tint=(0.971, 1.000, 0.994)` (F82); pure conductor reference |
| 20 | `brushed_copper` | Metal | `(0.932, 0.623, 0.522)` | `1.0` | `0.24` `[0.18–0.32]` | `0.0` | — | `Specular Tint=(0.982, 0.947, 0.945)` (F82), `Anisotropic=0.70`, optional light `Coat Weight=0.35`, `Coat Roughness=0.10` |
| 21 | `mirror_chrome` | Metal | `(0.654, 0.685, 0.701)` | `1.0` | `0.03` `[0.015–0.05]` | `0.0` | — | `Specular Tint=(0.688, 0.728, 0.798)` (F82); sharp specular benchmark |
| 22 | `velvet_fabric` | Cloth Sheen | `(0.068, 0.009, 0.014)` *(deep crimson)* | `0.0` | `0.84` `[0.78–0.90]` | `0.70` | `1.48` | `Sheen Weight=1.0`, `Sheen Roughness=0.32`, `Sheen Tint=(0.650, 0.085, 0.125)`, `Specular IOR Level=0.15` |
| 23 | `beeswax_sss` | Volumetric SSS | `(0.760, 0.575, 0.245)` | `0.0` | `0.36` `[0.28–0.44]` | `0.0` | `1.44` | `subsurface_method='RANDOM_WALK'`, `Subsurface Weight=1.0`, `Scale=0.015`, `Radius=(1.0, 0.55, 0.18)`, `Anisotropy=0.30` *(for **Jade**: base `(0.14, 0.42, 0.22)`, `IOR=1.66`, `Scale=0.018`, `Radius=(0.22, 0.85, 0.35)`, `Roughness=0.14`)* |
| 24 | `soap_bubble_thinfilm` | Thin Wall + Film | `(1.000, 1.000, 1.000)` | `0.0` | `0.005` `[0.00–0.01]` | `0.0` | `1.01` | **`Thin Wall=True`**, `Transmission Weight=1.0`, **`Thin Film Thickness=420.0`** (modulate `220–680 nm`), **`Thin Film IOR=1.333`** *(for **Tempered Steel**: `Metallic=1.0`, steel base, `Roughness=0.16`, `Thin Film Thickness=280–460 nm`, `Thin Film IOR=2.35`; for **Foliage Leaf**: `Thin Wall=True`, base `(0.095, 0.185, 0.038)`, `Roughness=0.38`, `Subsurface Weight=0.55`, `Coat Weight=0.25`, `Coat Roughness=0.22`)* |

---

## 4. Direct Implementation Reference for `materials.py`

### 4.1 Ready-to-Use Preset Dictionary Schema

```python
# Linear Rec.709 calibrated OpenPBR presets for Blender 5.3.1 Principled BSDF
# Every preset specifies:
#   - `props`: node-level properties applied BEFORE sockets (`distribution`, `subsurface_method`)
#   - `inputs`: Principled BSDF socket defaults (exact 5.3.1 names, Linear Rec.709 RGBA)
#   - `roughness_range`: (min_r, max_r) used to drive procedural micro/macro variation
#   - `eevee`: optional Material-level flags for EEVEE parity
MATERIAL_PRESETS: dict[str, dict] = {
    "brushed_steel": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.669, 0.639, 0.598, 1.0),
            "Metallic": 1.0,
            "Roughness": 0.24,
            "Specular Tint": (0.789, 0.823, 0.870, 1.0),
            "Anisotropic": 0.72,
            "Anisotropic Rotation": 0.0,
        },
        "roughness_range": (0.18, 0.32),
    },
    "anodized_aluminum": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.360, 0.390, 0.430, 1.0),
            "Metallic": 1.0,
            "Roughness": 0.28,
            "Specular Tint": (0.910, 0.936, 0.959, 1.0),
            "Anisotropic": 0.25,
            "Coat Weight": 0.15,
            "Coat Roughness": 0.25,
            "Coat IOR": 1.60,
        },
        "roughness_range": (0.22, 0.36),
    },
    "aged_brass": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.760, 0.610, 0.310, 1.0),
            "Metallic": 1.0,
            "Roughness": 0.34,
            "Specular Tint": (0.952, 0.979, 1.000, 1.0),
            "Anisotropic": 0.30,
        },
        "roughness_range": (0.24, 0.48),
    },
    "matte_plaster": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.760, 0.742, 0.708, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.88,
            "IOR": 1.50,
            "Diffuse Roughness": 0.75,
            "Specular IOR Level": 0.35,
            "Sheen Weight": 0.12,
            "Sheen Roughness": 0.80,
            "Sheen Tint": (0.85, 0.84, 0.82, 1.0),
        },
        "roughness_range": (0.82, 0.94),
    },
    "glazed_ceramic": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.725, 0.718, 0.695, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.38,
            "IOR": 1.50,
            "Diffuse Roughness": 0.20,
            "Coat Weight": 1.0,
            "Coat Roughness": 0.06,
            "Coat IOR": 1.52,
        },
        "roughness_range": (0.32, 0.45),
    },
    "travertine": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.585, 0.515, 0.415, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.68,
            "IOR": 1.52,
            "Diffuse Roughness": 0.55,
            "Specular IOR Level": 0.45,
        },
        "roughness_range": (0.55, 0.82),
    },
    "walnut_wood": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.135, 0.072, 0.038, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.48,
            "IOR": 1.50,
            "Diffuse Roughness": 0.25,
            "Coat Weight": 0.75,
            "Coat Roughness": 0.14,
            "Coat IOR": 1.50,
            "Coat Tint": (1.0, 0.96, 0.88, 1.0),
        },
        "roughness_range": (0.38, 0.62),
    },
    "linen_fabric": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.640, 0.595, 0.525, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.88,
            "IOR": 1.48,
            "Diffuse Roughness": 0.65,
            "Specular IOR Level": 0.25,
            "Sheen Weight": 0.55,
            "Sheen Roughness": 0.65,
            "Sheen Tint": (0.94, 0.91, 0.86, 1.0),
        },
        "roughness_range": (0.82, 0.94),
    },
    "clear_glass": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.984, 0.995, 0.995, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.015,
            "IOR": 1.52,
            "Transmission Weight": 1.0,
            "Transmission Dispersion Scale": 0.35,
            "Transmission Dispersion Abbe Number": 58.6,
        },
        "roughness_range": (0.005, 0.03),
        "eevee": {"use_raytrace_refraction": True},
    },
    "frosted_glass": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.955, 0.975, 0.975, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.26,
            "IOR": 1.52,
            "Transmission Weight": 1.0,
        },
        "roughness_range": (0.20, 0.34),
        "eevee": {"use_raytrace_refraction": True},
    },
    "obsidian_wet": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.028, 0.029, 0.032, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.18,
            "IOR": 1.50,
            "Coat Weight": 0.95,
            "Coat Roughness": 0.03,
            "Coat IOR": 1.333,
        },
        "roughness_range": (0.06, 0.30),
    },
    "emissive_warm": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.050, 0.045, 0.040, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.18,
            "IOR": 1.50,
            "Coat Weight": 0.80,
            "Coat Roughness": 0.05,
            "Emission Color": (1.000, 0.560, 0.210, 1.0),
            "Emission Strength": 8.0,
        },
        "roughness_range": (0.14, 0.22),
    },
    "emissive_cool": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.045, 0.050, 0.058, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.15,
            "IOR": 1.50,
            "Coat Weight": 0.80,
            "Coat Roughness": 0.04,
            "Emission Color": (0.680, 0.860, 1.000, 1.0),
            "Emission Strength": 6.0,
        },
        "roughness_range": (0.12, 0.20),
    },
    "rubber_matte": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.032, 0.032, 0.034, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.68,
            "IOR": 1.52,
            "Diffuse Roughness": 0.35,
            "Specular IOR Level": 0.45,
            "Sheen Weight": 0.15,
            "Sheen Roughness": 0.75,
            "Sheen Tint": (0.55, 0.55, 0.58, 1.0),
        },
        "roughness_range": (0.58, 0.78),
    },
    "car_paint": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.340, 0.018, 0.022, 1.0),
            "Metallic": 0.75,
            "Roughness": 0.32,
            "IOR": 1.50,
            "Specular Tint": (0.920, 0.220, 0.180, 1.0),
            "Coat Weight": 1.0,
            "Coat Roughness": 0.035,
            "Coat IOR": 1.55,
        },
        "roughness_range": (0.28, 0.38),
    },
    "water_clear": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.969, 0.996, 0.997, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.01,
            "IOR": 1.3325,
            "Transmission Weight": 1.0,
            "Transmission Dispersion Scale": 0.20,
            "Transmission Dispersion Abbe Number": 55.7,
        },
        "roughness_range": (0.00, 0.02),
        "eevee": {"use_raytrace_refraction": True},
    },
    "skin_sss": {
        "props": {"distribution": "MULTI_GGX", "subsurface_method": "RANDOM_WALK_SKIN"},
        "inputs": {
            "Base Color": (0.623, 0.433, 0.343, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.42,
            "IOR": 1.40,
            "Diffuse Roughness": 0.10,
            "Subsurface Weight": 1.0,
            "Subsurface Radius": (0.482, 0.169, 0.109),
            "Subsurface Scale": 0.005,
            "Subsurface IOR": 1.40,
            "Subsurface Anisotropy": 0.80,
            "Coat Weight": 0.12,
            "Coat Roughness": 0.28,
            "Coat IOR": 1.47,
            "Sheen Weight": 0.18,
            "Sheen Roughness": 0.65,
            "Sheen Tint": (0.95, 0.90, 0.85, 1.0),
        },
        "roughness_range": (0.32, 0.50),
    },
    "crystal_dispersive": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.995, 0.998, 1.000, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.008,
            "IOR": 1.65,
            "Transmission Weight": 1.0,
            "Transmission Dispersion Scale": 1.0,
            "Transmission Dispersion Abbe Number": 34.0,
        },
        "roughness_range": (0.00, 0.02),
        "eevee": {"use_raytrace_refraction": True},
    },
    "polished_gold": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (1.000, 0.773, 0.307, 1.0),
            "Metallic": 1.0,
            "Roughness": 0.08,
            "Specular Tint": (0.971, 1.000, 0.994, 1.0),
        },
        "roughness_range": (0.04, 0.14),
    },
    "brushed_copper": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.932, 0.623, 0.522, 1.0),
            "Metallic": 1.0,
            "Roughness": 0.24,
            "Specular Tint": (0.982, 0.947, 0.945, 1.0),
            "Anisotropic": 0.70,
        },
        "roughness_range": (0.18, 0.32),
    },
    "mirror_chrome": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.654, 0.685, 0.701, 1.0),
            "Metallic": 1.0,
            "Roughness": 0.03,
            "Specular Tint": (0.688, 0.728, 0.798, 1.0),
        },
        "roughness_range": (0.015, 0.05),
    },
    "velvet_fabric": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (0.068, 0.009, 0.014, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.84,
            "IOR": 1.48,
            "Diffuse Roughness": 0.70,
            "Specular IOR Level": 0.15,
            "Sheen Weight": 1.0,
            "Sheen Roughness": 0.32,
            "Sheen Tint": (0.650, 0.085, 0.125, 1.0),
        },
        "roughness_range": (0.78, 0.90),
    },
    "beeswax_sss": {
        "props": {"distribution": "MULTI_GGX", "subsurface_method": "RANDOM_WALK"},
        "inputs": {
            "Base Color": (0.760, 0.575, 0.245, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.36,
            "IOR": 1.44,
            "Subsurface Weight": 1.0,
            "Subsurface Radius": (1.0, 0.55, 0.18),
            "Subsurface Scale": 0.015,
            "Subsurface Anisotropy": 0.30,
        },
        "roughness_range": (0.28, 0.44),
    },
    "soap_bubble_thinfilm": {
        "props": {"distribution": "MULTI_GGX"},
        "inputs": {
            "Base Color": (1.000, 1.000, 1.000, 1.0),
            "Metallic": 0.0,
            "Roughness": 0.005,
            "IOR": 1.01,
            "Thin Wall": True,
            "Transmission Weight": 1.0,
            "Thin Film Thickness": 420.0,
            "Thin Film IOR": 1.333,
        },
        "roughness_range": (0.00, 0.01),
        "eevee": {"use_raytrace_refraction": True, "thickness_mode": "SLAB"},
    },
}
```

### 4.2 Quantitative Look-Dev Gate Rules (`audit_materials`)

Recommended validation checks in `materials.py`'s `audit_materials(scene)` aligned with `SPEC.md`:
1. **Opaque Dielectric Albedo Gate:** For materials with `Metallic < 0.5`, `Transmission Weight < 0.5`, and `Emission Strength == 0.0`, compute Rec.709 linear luminance $Y = 0.2126R + 0.7152G + 0.0722B$:
   - Flag **ERROR** if $Y > 0.90$ or $Y < 0.015$ (physically invalid albedo).
   - Flag **WARN** if $0.85 < Y \le 0.90$ (near-clipped white; prefer `<= 0.85`).
2. **Roughness Dynamic Range Gate:** Collect effective roughness (considering `Coat Roughness` when `Coat Weight >= 0.5`, and evaluating linked `Map Range` bounds if present) across all active scene materials:
   - Flag **WARN** if `min_roughness > 0.08` OR `max_roughness < 0.80` (compressed "plastic CG" roughness dynamic range).
   - Flag **WARN** for any hero material with an **unlinked** `Roughness` socket stuck at default `0.50` (flat scalar roughness).
3. **Binary Metallic Gate:** Flag **WARN** if `0.10 < Metallic < 0.90` AND `Metallic` is unlinked AND `Coat Weight < 0.5` (unmotivated non-physical semi-metal).
4. **Node Graph & 5.3.1 Hygiene Gate:**
   - Flag **WARN** if `bsdf.distribution == 'GGX'` instead of `'MULTI_GGX'`.
   - Flag **WARN** if `bsdf.subsurface_method == 'RANDOM_WALK_LEGACY'` (deprecated).
   - Flag **WARN** if `Thin Film Thickness > 0` and (`abs(Thin Film IOR - 1.0) < 0.02` or `abs(Thin Film IOR - IOR) < 0.02`) — degenerate zero-contrast thin film!
   - Flag **WARN** if Cycles-only features (`Diffuse Roughness > 0`, `Anisotropic != 0`, `Transmission Dispersion Scale > 0`, `Thin Film Thickness > 0`, `RANDOM_WALK` SSS) are used while `scene.render.engine == 'BLENDER_EEVEE'` (documenting fallback/expectations).

---

## 5. Verified Sources & Attribution

- **Blender 5.3.1 Binary Inspection:** `/Applications/Blender.app/Contents/MacOS/blender` (`5.3.1`, hash `6dba84d904e6`, built `2026-12-08`).
- **Blender 5.3 Official Manual — Principled BSDF:** `https://docs.blender.org/manual/en/5.3/render/shader_nodes/shader/principled.html`
- **Academy Software Foundation — OpenPBR Surface:** `https://academysoftwarefoundation.github.io/OpenPBR`
- **Physically Based Material Database (v2.2, CC0 1.0):** Anton Palmqvist, `https://api.physicallybased.info/v2/materials` (sourced from Polyanskiy `refractiveindex.info`).
- **TexelAtlas Look-Dev & BRDF Guides:** `https://texelatlas.wrong.systems/guides/blender.md`, `/t/disney-principled-brdf.md`, `/t/openpbr-surface.md`, `/t/clearcoat-layer.md`, `/t/anisotropic-ggx.md`, `/t/charlie-sheen.md`, `/t/thin-film-iridescence.md`, `/t/oren-nayar.md`, `/t/kulla-conty-multiscatter.md`, `/t/christensen-burley-sss.md`.
- **Foundational Papers:** Burley (SIGGRAPH 2012/2015), Oren & Nayar (SIGGRAPH 1994), Christensen & Burley (SIGGRAPH 2015), Heitz et al. (ACM TOG 2016), Estevez & Kulla (SIGGRAPH 2017), Belcour & Barla (ACM TOG 2017).
