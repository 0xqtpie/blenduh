# Materials & Procedural Textures (Blender 5.3.1)

> **TL;DR**
> 1. Start from a preset: `B.material(obj, "<preset>", color="#hex", wear=, smudge=, dust=)`. All 21 are render-calibrated, metre-scaled and never have flat roughness.
> 2. Albedo is linear. Opaque dielectrics sit at luminance 0.02–0.85. Metals use measured F0 in `Base Color` plus F82 in `Specular Tint`. Metallic is 0 or 1.
> 3. Roughness separates materials more than colour does. Give the scene one crisp anchor (≤ 0.08) and one matte anchor (≥ 0.80), and drive every hero roughness from a texture.
> 4. Texture features are sized in metres (`scale_m`, Object coordinates). Use `UV` only for `uv_dot_grid` and directional work.
> 5. 5.3.1 traps: Musgrave is gone, `ShaderNodeMix` Factor defaults to 1.0, and Mix/Glare/ColorBalance share socket names (address by identifier). `Subsurface IOR` needs `RANDOM_WALK_SKIN` set first.

## 1. The 21 presets (`B.MATERIAL_PRESETS`)

| Preset | Class | Built-in pattern | Roughness band | Notes |
|---|---|---|---|---|
| `anodized_aluminum` | metal | `anodized_grain` | 0.24–0.33 | bead-blasted satin: slate F0 (0.36, 0.39, 0.43), Anisotropic 0.25, thin coat 0.15, 0.35 mm bead, bump 0.012 |
| `brushed_steel` | metal | `brushed_metal` | 0.18–0.32 | stainless F0, Anisotropic 0.72 |
| `aged_brass` | metal | none | 0.24–0.48 | patinated F0 (0.76, 0.61, 0.31) |
| `brushed_copper` | metal | `brushed_metal` | 0.18–0.32 | measured Cu F0/F82 |
| `mirror_chrome` | metal | none | 0.015–0.05 | F0 0.65–0.70: chromium is darker than artists assume |
| `painted_metal` | dielectric | none | 0.28–0.46 | coat 0.35; add `wear=` for chipped edges |
| `glazed_ceramic` | dielectric | `ceramic_glaze` | 0.32–0.45 base | coat 1.0 @ 0.06, Coat IOR 1.52 |
| `matte_plaster` | dielectric | none | 0.82–0.94 | Diffuse Roughness 0.75, light sheen |
| `concrete` | dielectric | `concrete` | 0.70–0.92 | board-form lines + tie holes |
| `weathered_stone` | dielectric | `weathered_stone` | 0.58–0.88 | strata, pits, cavity dirt |
| `walnut_wood` | dielectric | `wood_grain` | 0.38–0.62 | lacquer coat 0.75, Coat Tint (1, 0.96, 0.88) |
| `linen_fabric` | dielectric | `woven_fabric` | 0.82–0.94 | sheen 0.55, weave 1 cm `scale_m` |
| `plastic_matte` | dielectric | none | 0.52–0.74 | IOR 1.46 |
| `plastic_gloss` | dielectric | none | 0.08–0.18 | IOR 1.49 |
| `rubber_matte` | dielectric | none | 0.58–0.78 | albedo 0.032, faint sheen |
| `rubber_translucent` | dielectric | none | 0.34–0.50 | smoky silicone (0.14, 0.15, 0.17), Random Walk SSS 0.65 @ 8 mm (synth pads, gummy parts; never chalk white unlit) |
| `obsidian_gloss` | dielectric | none | 0.03–0.12 | albedo 0.03, coat 0.6 @ 0.02 |
| `clear_glass` | glass | none | 0.008–0.016 | architectural glazing: IOR 1.48, Transmission 1.0 (v2.0: no milky diffuse haze when backlit), **Thin Wall on by default** for flat windows (no double-refraction distortion); `thin_wall=False, ior=1.52` makes true solid refracting glass for lenses, ice cubes, crystal and bottles (crown 1.52, optical flint 1.62, ice 1.31); glass presets raise Cycles transmission / transparent bounces to ≥ 8, shadow rays pass via Light Path `Is Shadow Ray` → Transparent BSDF (`shadow_transparent=False` to disable), dispersion 0.35 @ Abbe 58.6 |
| `frosted_glass` | glass | `frosted_glass` | 0.20–0.34 | sand-blast micro bump |
| `emissive` | emissive | none | 0.14–0.24 | 3000 K, strength 2.5; override `temp_k=`, `strength=` |
| `obsidian_magma` | emissive | `obsidian_magma` | 0.04–0.09 | v3.0: jet-black #050507 glass (0.0015, 0.0015, 0.0021), IOR 1.52, coat 0.9 @ 0.02; 75–85 % unbroken glass split by sparse bold 0.18 m tectonic plates with crisp 0.05 fissures + 25 % hairlines, dark crimson → molten orange ramp calibrated to stay orange-red under AgX, strength 3.5 (`strength=` and `emission_strength=` are aliases) |

```python
m = B.material(body, "anodized_aluminum", color="#2b2f36", wear=0.15, smudge=0.2)
B.material([cap, foot], "brushed_steel", name="Steel", roughness=0.22)   # one shared material
B.material(pane, "clear_glass", thin_wall=True)            # any Principled input as snake_case
B.material(lens, "clear_glass", thin_wall=False, ior=1.52)  # solid optical glass: lens, ice, bottle
B.material(lamp, "emissive", temp_k=2700, strength=2.0)
B.material(core, "obsidian_magma", strength=5.0)           # same as emission_strength=5.0; passing both raises
B.material(slab, "concrete", scale_m=0.2, use_textures=False)   # inline breakup only
B.audit_materials()        # MAT_MISSING / ILLEGAL_ALBEDO / MID_METALLIC / ZERO_THICK_GLASS; WARN FLAT_ROUGHNESS
```

- `color` takes sRGB hex or a linear tuple. Opaque dielectric albedo is clamped into luminance 0.02–0.85; metals are capped at F0 ≤ 1.
- `roughness=` re-centres the preset's band; the procedural breakup stays.
- Reruns rebuild the material in place (never `.001`).
- `MAT_SINGLE_HERO` warns when several hero parts share one material. Split body and trim.

**Imperfections (any material):** `wear` (0..1) = chipped convex edges: brighter base, roughness +0.22, bump step. `smudge` = handling marks, roughness ±0.12·smudge. `dust` = matte layer on faces with normal Z > 0.65, roughness pulled toward 0.85. `scale_m` sets the base feature size. Wear follows use: handles polished, crevices dirty, tops dusty. Typical values: 0.1–0.25 for "used", above 0.5 for "abandoned". **Metals (Metallic > 0.5) wear clean:** `wear` becomes a chip-free Bevel edge polish toward the bare-metal Specular Tint (roughness −0.04, no bump, Cycles-only), and `smudge` is smooth ≥ 8 cm roughness noise of ±0.05·smudge — never blotches. Pass `wear_color=` to force the chipped-paint look. `B.add_imperfections(mat, wear=, smudge=, dust=)` splices them onto any existing material.

**Printed graphics (legends, labels, screens, dot glazes):** never model text as geometry or hand-paint a texture.
`cv = B.decal_canvas(1280, 480, bg=None)` gives an anti-aliased sRGB RGBA canvas (normalized, y-down) with chainable `.text`, `.tick_ring`, `.waveform`, `.grid`, `.dot_grid`, `.rounded_rect`, `.circle`, `.line`, `.arc`.
**Typography:** `cv.text(x, y, "VERITA 1:1.7 f=40mm", scale=6, align="left", font="sans")` sets real vector TrueType type through Blender's own font engine (4×4 supersampled, true lowercase, no temporary datablocks left behind). `font="sans"` (default) is Inter, `font="mono"` is DejaVu Sans Mono (serial numbers, readouts, scales), a `.ttf` / `.otf` / `.woff2` path uses that face, and `font="stroke"` is the legacy 5×7 geometric stroke font (uppercase only — it reads as CG lettering on a hero, keep it for retro / dot-matrix moods). Cap height is `7 × scale` px (or `size=` as a fraction of canvas height); `letter_spacing` adds cells of `scale` px; `bold=True` or `weight=0.6–2.5` sets stroke weight. `style="pixel"` stays the exact dot-matrix OLED look. Outside Blender, or if a font fails to load, text falls back to the stroke font.
`B.apply_decal(obj, cv)` packs it and composites it over the existing material on the `+Z` face only (`plane="XZ"` → `-Y` front; stack several; reruns rebuild in place). Ink gets its own roughness / metallic 0.
`emissive_strength=3.0` makes a glowing OLED/LCD display; `use_uv=True` wraps a REPEAT pattern through the UV map (lathe cups, vases).
**Supplied logos and artwork:** `B.apply_decal(obj, image_path="/abs/logo.png", region=(-0.04, 0.04, -0.01, 0.02))` loads the file once, packs it, composites a transparent PNG by its straight alpha (no box) and, for image files, defaults to `fit="contain"` (aspect kept, centred in `region`, the local `(u_min, u_max, v_min, v_max)` box; `fit="stretch"` fills it). Each decal tags `obj["blenduh_decal_regions"]`, and `B.review` aims its DETAIL 100% panel at the largest on-camera decal: read the legend there, not in the HERO panel.

## 2. Physical bounds

| Linear albedo (luminance) | Meaning | Examples |
|---|---|---|
| < 0.015 | illegal black, a shading hole | none (lab materials only) |
| 0.02–0.05 | real darks | charcoal 0.020, tyre 0.023, asphalt 0.043 |
| 0.05–0.18 | dark organics | walnut 0.08–0.14, grass, 18% grey card |
| 0.18–0.55 | minerals, clay | brick, terracotta, concrete 0.51 |
| 0.65–0.85 | whites | porcelain 0.745, paper 0.80–0.88, snow 0.85 |
| > 0.85 opaque | illegal | chalky highlights, fireflies (audit FAILs > 0.88) |

Transmissive glass and water are the exception: `Base Color` is transmittance, 0.97–1.0.

| Metal | F0 `Base Color` (linear) | F82 `Specular Tint` |
|---|---|---|
| Gold | (1.000, 0.773, 0.307) | (0.971, 1.000, 0.994) |
| Brass | (0.910, 0.778, 0.423); aged (0.68, 0.54, 0.28) | (0.952, 0.979, 1.000) |
| Copper | (0.932, 0.623, 0.522) | (0.982, 0.947, 0.945) |
| Aluminium | (0.916, 0.923, 0.924) | (0.910, 0.936, 0.959) |
| Stainless | (0.669, 0.639, 0.598) | (0.789, 0.823, 0.870) |
| Chromium | (0.654, 0.685, 0.701) | (0.688, 0.728, 0.798) |
| Silver | (0.991, 0.985, 0.974) | (0.994, 0.995, 0.998) |
| Titanium | (0.441, 0.400, 0.361) | (0.865, 0.906, 0.946) |

Fractional metallic is valid only in mask transitions (rust, paint chips) and under a full coat for flake car paint (0.65–0.85). Keep `distribution='MULTI_GGX'`.

**Roughness separation.** 0.00–0.04 water, glass, mirror chrome; 0.05–0.15 glaze, lacquer, polished stone; 0.15–0.35 brushed and anodized metal, frosted glass; 0.35–0.55 skin, leather, satin paint; 0.55–0.78 rubber, raw wood, dry concrete; 0.78–0.95 plaster, linen, terracotta. A scene clustered at 0.4–0.6 reads as one plastic. Even factory finishes vary ±0.03–0.08.

## 3. Procedural patterns (`B.build_pbr_pattern`)

Replaces the material's tree with a macro (0.3–2 m) + meso (identity) + micro (grain) network. Base Color, Roughness and Bump all vary. Unknown parameters raise `TypeError` listing the valid ones. `B.pattern_params(name)` returns the defaults. Common parameters: `coords` (`"OBJECT"|"UV"|"GENERATED"`), `seed`, `uv_size_m`. Add `B.add_imperfections` afterwards.

| Pattern | Key params (defaults) | Use |
|---|---|---|
| `brushed_metal` | `scale_m=0.0015`, `anisotropy=0.65`, `brush_axis="X"`, `tarnish=0.35` | linear brushed panels |
| `anodized_grain` | `scale_m=0.00035`, `roughness=0.28` (band −0.04/+0.05), `bump_strength=0.012` | bead-blasted satin anodized casings |
| `ceramic_glaze` | `coat_weight=1.0`, `speckle_density=0.18`, `scale_m=0.006` | glazed pottery |
| `weathered_stone` | `roughness_range=(0.62, 0.88)`, `scale_m=0.045`, `bump_strength=0.6` | rock, masonry |
| `concrete` | `formwork="board"`, `board_m=0.15`, `tie_spacing_m=0.6`, `tie_radius_m=0.012` | architecture |
| `wood_grain` | `grain_axis="X"`, `scale_m=0.005`, `dark_color` | furniture, end grain rings |
| `woven_fabric` | `scale_m=0.003`, `sheen_weight=0.8`, `secondary_color` | linen, cotton, upholstery |
| `wet_surface` | `wetness=0.45`, `puddle_size_m=0.8`, `scale_m=0.008` | wet stone and asphalt: puddles roughness 0.03–0.05, dry 0.82–0.90, water coat IOR 1.33 |
| `frosted_glass` | `roughness=0.32`, `ior=1.5`, `thin_wall=False`, `tint` | etched glass |
| `obsidian_magma` | `crack_scale_m=0.18`, `crack_width=0.05`, `emission_strength=3.5` (alias `strength=`), `obsidian_roughness=(0.04, 0.09)`, `base_color=(0.0015, 0.0015, 0.0021)`, `coat_weight=0.9` | sparse, domain-warped tectonic fissures with a concave valley bump in mostly unbroken black glass |
| `uv_dot_grid` | `coords="UV"`, `repeat_u=12`, `repeat_v=12`, `dot_radius=0.28`, `dot_color="#1d3f9b"`, `shape="dots"\|"stripes"\|"checker"` | dots and labels that must stay round |

Object coordinates: Mapping Scale = 1 / feature size, so a 5 mm ring stays 5 mm on any unit-scale object. Apply scale first, because object space ignores it. Procedural 3D noise never tiles, so triplanar projection is unnecessary.

## 4. Layering recipes (Principled 5.3.1 sockets)

- **Coat:** car paint 1.0 @ 0.03–0.06, IOR 1.55; glaze 1.0 @ 0.04–0.10, IOR 1.52; lacquered walnut 0.85–1.0 @ 0.08–0.16. Leave `Coat Normal` unlinked over pores and weave.
- **Sheen** (always Microfiber in Principled; there is no sheen enum): velvet weight 1.0, sheen roughness 0.25–0.42; linen 0.45–0.65 @ 0.55–0.75; dust 0.15–0.35.
- **SSS:** `Subsurface Scale` default 0.005 m. Mean free path = Scale × Radius. Wax 0.012–0.020, jade 0.015–0.025, marble weight 0.35–0.60. Porcelain glaze: SSS 0, use Coat. Jelly-looking ceramic means the scale is too large.
- **Dispersion (Cycles):** `Transmission Dispersion Scale` 0.5–1.0 and `Transmission Dispersion Abbe Number`: crown glass 58.6, quartz 67.8, flint 30–36, stylised crystal 15–25. Lower Abbe = stronger rainbow. Needs ≥ 128–256 spp.
- **Thin film:** `Thin Film Thickness` in nm, strongest at 100–1000. Soap 220–680 with IOR 1.333; tempered steel 180–520 with IOR 2.2–2.5. Iridescence vanishes if film IOR = 1.0 or equals the base IOR.
- **Anisotropy** (Cycles): brushed 0.55–0.85. Turned or radial parts use `ShaderNodeTangent(direction_type='RADIAL', axis='Z')`; the anisotropic metal presets (all except `mirror_chrome`) wire this tangent for you.

## 5. Blender 5.3.1 shader traps

| Trap | Fix |
|---|---|
| `ShaderNodeTexMusgrave` → "undefined" | `ShaderNodeTexNoise.noise_type` = `FBM` / `MULTIFRACTAL` / `RIDGED_MULTIFRACTAL` / `HYBRID_MULTIFRACTAL` / `HETERO_TERRAIN`; `normalize=False` for classic amplitude |
| `ShaderNodeMix` created from Python has Factor **1.0** (outputs B) | `B.new_mix_node(tree, data_type="RGBA", factor=0.5)` always sets it |
| Mix sockets share names (`A`, `B`, `Factor`, `Result`) | set `data_type` first, then `B.mix_socket(node, "Factor")` → `Factor_Float`, `A_Color`, `Result_Color`; `inputs["A_Color"]` raises `KeyError` |
| `bsdf.inputs["Subsurface IOR"]` → `KeyError` | `bsdf.subsurface_method = 'RANDOM_WALK_SKIN'` first (then IOR 1.4, anisotropy 0.8 for skin) |
| Socket assignment never clamps (`Roughness = -10` succeeds) | `B.set_bsdf_input(bsdf, "Coat Weight", 0.5)` raises on typos and lists valid names |
| Legacy names: `Specular`, `Clearcoat`, `Transmission`, `Sheen`, `Emission` | `Specular IOR Level`, `Coat Weight`, `Transmission Weight`, `Sheen Weight`, `Emission Color`; `Specular Tint` and `Sheen Tint` are now RGBA |
| `mat.use_nodes` → DeprecationWarning | new materials already have `node_tree`; use `B.ensure_material_nodes(mat)` |
| Glass black in EEVEE | `mat.use_raytrace_refraction = True` + `scene.eevee.use_raytracing = True` (glass presets set the first; blenduh's EEVEE tiers set the second) |
| Single-plane window glass | `thin_wall=True` (in EEVEE plus `thickness_mode='SLAB'`, which blenduh sets) |
| Thick lens / ice / bottle looks flat, like a window | `thin_wall=False, ior=1.52` (blenduh sets `thickness_mode='SPHERE'` and Cycles transmission bounces ≥ 8; fewer bounces turn thick glass black) |
| Edge wear invisible | Bevel node is Cycles-only, needs hard edges, and reads ~0 on beveled meshes. `AO(inside=True)` works in both engines. `B.add_edge_wear_mask` uses `max(Bevel, AO_inside)` |
| Pointiness | Cycles-only, constant 0.5 in EEVEE, useless on low-poly |
| `mat.blend_method = 'CLIP'` silently becomes dithered; `shadow_method` removed | `mat.surface_render_method = 'DITHERED' \| 'BLENDED'`, `use_transparent_shadow` |
| Gabor `Value` is signed (−1…1) | remap before using it as a mask |
