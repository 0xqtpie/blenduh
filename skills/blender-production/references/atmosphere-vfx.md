# Atmosphere, Water, Glow & Physics (Blender 5.3.1)

> **TL;DR**
> 1. Fog lives in a **bounded** closed domain mesh with a volume-only material. Never put a Volume on the World with a sky or sun: an infinite medium took a sky+sun frame from mean 0.85 to **0.0003** (black).
> 2. Density is per metre. Aim for optical depth 0.3–1.0 across the frame: room 0.03–0.08, outdoor 0.003–0.01, god-ray shafts 0.05–0.10 with anisotropy 0.7–0.85 and the camera within ~30° of the light.
> 3. "Wet" is roughness contrast first: puddles 0.03–0.05 against dry 0.82–0.90, base darkened 0.3–0.5×, plus something bright to reflect (`wet_surface` pattern).
> 4. Glow keeps its colour when effective emission (strength × 2^exposure) stays moderate and the hue comes from a red-orange ramp or a low Kelvin. AgX rolls an over-driven emitter toward white.
> 5. Physics bakes headless: `bpy.ops.ptcache.bake_all(bake=True)` and `simulation_nodes_cache_bake`. `rigidbody.bake_to_keyframes` crashes headless, so record matrices instead.

## 1. Bounded fog domain

```python
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 2.5)); dom = bpy.context.object
dom.name = "FogDomain"; dom.scale = (10, 12, 5); B.apply_scale(dom)
m = bpy.data.materials.new("FogMat"); nt = B.ensure_material_nodes(m)
nt.nodes.remove(nt.nodes["Principled BSDF"])                     # volume only, no surface
pv = nt.nodes.new("ShaderNodeVolumePrincipled")
pv.inputs["Density"].default_value = 0.05
pv.inputs["Anisotropy"].default_value = 0.75                     # Henyey-Greenstein g
nt.links.new(pv.outputs["Volume"], nt.nodes["Material Output"].inputs["Volume"])
dom.data.materials.append(m); dom.hide_select = True            # not in HERO: audits and frame() skip it
```

- The domain must be closed with outward normals, sized to the visible area plus the light path. Indoors, fit it to the room interior. The camera may sit inside it (Cycles handles that).
- Keep the domain out of `HERO`: it would dominate framing bounds and the geometry audit.
- **Heterogeneous mist:** Texture Coordinate `Object` → Noise (scale 1–2, detail 3–4) → Map Range (0.4–0.7 → 0.2×–1.8× density) → Density. This costs nothing extra in unbiased mode. Use real geometry, not volume noise, for dust motes.
- **Set dressing shortcut:** `B.mist_volume("Mist", size=(24, 24, 2.2), density=0.035)` builds this bounded domain for you (height falloff, noise wisps, soft edges, `exclude_box=` to keep an interior clear, `emission_strength=` for heat-lit smoke).
  Pair it with `B.terrain_patch` (flat inside `flat_radius`), `B.tree_line` / `B.pine_tree` (organic pines with sky gaps, not cones) and `B.scatter(name, terrain, [rocks], avoid=hero)` (GN Poisson, sources hidden) so exteriors never sit on a stark flat horizon.
  All are idempotent by name and deterministic per `seed`. Volume objects are tagged `blenduh_volume` so `render(clay=True)` hides them.
  Keep mist density 0.03–0.05 per metre over a 2–3 m tall slab; the sun and sky must still read through it.
  **Soft edges:** density fades to exactly 0 inside an ellipsoidal mask before any of the six walls, so a box edge never shows, even backlit against black. `edge_softness=0.45` (0–0.95) sets how far in the fade starts: 0.2 for a mist bank that fills a valley wall to wall, 0.6–0.8 for a drifting patch with no visible bounds.
  **Lacy pines:** `B.pine_tree(name, height=8.5, openness=0.45, bare_trunk=0.22)` builds separated whorls of drooping boughs with sky gaps between them and a bare lower trunk. `openness` runs from 0 (dense, near-black silhouette) to 1 (airy, see-through crown); `bare_trunk` is the bare fraction of the height (0.05–0.6, seeded 0.18–0.25 by default). `B.tree_line(..., openness=0.45)` jitters it ±0.12 per tree. Backlit dusk tree lines read best at 0.4–0.6; at 0.2 they merge into one dark wall.
- **Exponential height fog:** `Geometry.Position` → Separate Z → divide by −H (falloff height 2–10 m) → Exponent → × base density → Density. Clip the domain top at 4–5 H. `Position` keeps the fog fixed in the world; use `Texture Coordinate.Object` to make it travel with the domain.
- Phase functions: `ShaderNodeVolumeScatter.phase` ∈ `HENYEY_GREENSTEIN` (fog, shafts, smoke), `FOURNIER_FORAND` (seawater), `DRAINE`, `RAYLEIGH` (clear-air blue), `MIE` (droplets, `Diameter` µm). Principled Volume is always HG.

## 2. God rays

| Variant (10×12×5 m room, window, sun outside) | Result |
|---|---|
| density 0.06, sun 6, world 0.5 | shaft barely visible |
| density 0.2 | room crushed by extinction, shaft **weaker** |
| **density 0.1, sun 30, world 0.05, g 0.8, 128 spp + OIDN** | clear cinematic shaft |
| same at 64 spp, no denoise | noise 20× worse |
| `volume_bounces=2` | brighter haze, shafts lose contrast |

- **Backlight the fog.** HG at 30° off the light axis with g 0.75 is ~3.2× isotropic; at 60° it is ~0.6×. Turn the camera toward the window or sun.
- Key 10–50× brighter than ambient. Keep the world dim (≈ 0.05) so unlit fog stays dark.
- A sharp occluder makes sharp shafts: sun angle 0.5–1°, spot `shadow_soft_size` ≤ 0.05, real mullions or leaves as the gobo.
**Cycles volume settings**
- Volumes are unbiased null-scattering by default (`volume_biased=False`). In that mode `volume_step_rate` and `volume_max_steps` do nothing (pixel-identical renders).
- blenduh's tiers set `volume_bounces=2`. Set `scene.cycles.volume_bounces = 0` for crisp shafts; keep 1–2 for thick smoke and clouds.
- Always OIDN, ≥ 128 spp, indirect clamp 3–10.

**EEVEE volume settings**
- `scene.eevee.use_volumetric_shadows = True`: off by default, which means no shafts.
- `volumetric_tile_size = '4'` (`'2'` for close shafts), `volumetric_end` just past the far wall, samples 64–128.
- EEVEE volumes receive unoccluded world light. Indoors use world strength ≈ 0 (blue haze 0.39 vs 0.012).

## 3. Water and wet surfaces

**Wet terrace / puddles:** `B.material(ground, "weathered_stone")` for dry stone, or `B.build_pbr_pattern(mat, "wet_surface", wetness=0.45, puddle_size_m=0.8)`. Puddles get roughness 0.03–0.05, dry areas 0.82–0.90, a water coat (IOR 1.33) and a darkened base.
Wet-read cues, in order of impact:
1. Roughness contrast: about 80% of the read.
2. Base darkened 0.3–0.5×, because water fills the pores.
3. Bump flattened inside puddles, with only micro ripples (Wave `RINGS`).
4. Something bright to reflect: lamp, sky gradient, lit window. A puddle with nothing to reflect reads as a dark stain.
5. A low camera (0.5–1.2 m) at grazing angles.

**Ocean (`OCEAN` modifier)**
- `geometry_mode='GENERATE'`, `resolution` 7–10 (verts per side = res² + 1), `spatial_size` = the patch metres the shot needs.
- `wind_velocity` 3–6 calm / 8–15 choppy / 30 storm. `choppiness` ≤ 1.5; above that it self-intersects.
- `spectrum`: `PIERSON_MOSKOWITZ` (open sea) or `JONSWAP` (fetch-limited).
- Animate `time` linearly, about 1 s per 24 frames: `B.key(sea, 'modifiers["Ocean"].time', {1: 1.0, 241: 11.0}, interpolation="LINEAR")`.
- Rendering needs no bake. `ocean_bake` returns immediately and writes files asynchronously.
- `use_foam=True` + `foam_layer_name="foam"` gives a mesh attribute; read it with `ShaderNodeAttribute`. With `DISPLACE`, match `spatial_size` to the mesh and subdivide first.
- Shader: base (0, 0.03, 0.04), roughness 0.02–0.06, IOR 1.333, Transmission 1.0, plus `Volume Absorption` teal (0.1, 0.45, 0.42) at density 1–3 for depth. `shade_smooth()` it.
- Light it with a low sun (5–15°): the glint sells the scale.

**Liquids in glass**
- A separate closed liquid mesh overlapping the inner wall by ~0.1 mm: no air gap, not coplanar.
- IOR: water 1.33, spirits 1.36, oil 1.47. Colour comes from `Volume Absorption`, not base colour.
- Cycles `transmission_bounces` ≥ 8.

## 4. Glass, crystal, caustics

- **Dispersion (Cycles only):** `B.material(gem, "clear_glass", roughness=0.01, ior=1.6, transmission_dispersion_scale=1.0, transmission_dispersion_abbe_number=25)`.
  - Lower Abbe = stronger fire: crown 58.6, flint 30–36, stylised 15–25.
  - `ShaderNodeBsdfGlass` has no dispersion socket, and there is no `Dispersion` socket in 5.x. Needs ≥ 128–256 spp.
- Facet the crystal (flat shading) so each face throws a distinct refraction. For an internal glow, put a Principled Volume on the same material's Volume output (density 0–0.05, emission 0.3–2). Iridescent rims: `thin_film_thickness=200–600` nm, `thin_film_ior=1.3–1.5`.
- **MNEE caustics:** `obj.cycles.is_caustics_caster = True` (glass), `floor.cycles.is_caustics_receiver = True`, `light.cycles.is_caustics_light = True`.
  - Spot and area lights only; the sun gives none. `caustics_refractive=False` also kills MNEE.
  - Costs ~20× a normal render. EEVEE fake: an emissive Voronoi `DISTANCE_TO_EDGE` decal under the object.

## 5. Glow, lava and embers under AgX

- Start from `B.material(core, "obsidian_magma")` (strength 3.5; `strength=` is an alias of `emission_strength=`):
  - jet-black #050507 obsidian (albedo 0.0015, roughness 0.04–0.09, IOR 1.52, coat 0.9 @ 0.02): 75–85 % of the surface stays unbroken glass;
  - sparse, bold Voronoi `DISTANCE_TO_EDGE` fissures (width 0.05) on a domain warp, recessed in a concave valley bump with no coat inside the cracks, plus 25 %-strength hairlines: never soccer-ball cells, webby veins or busy marbling;
  - dark crimson → deep crimson-red → molten orange ramp whose hottest core peaks at linear R ≈ 1.6 at strength 3.5 (above R ≈ 1.8 AgX rolls it to pale salmon / white). `crack_scale_m` = plate size (default 0.18 m).
- **Keep the orange-red:** AgX desaturates highlights toward white as they approach its ceiling.
  - Hold effective emission at roughly 2–6 on the cracks. Keep the hue from the ramp or Blackbody 1200–1600 K; above ~2000 K reads yellow-white.
  - Check the `B.render(...)` stats: clipped under 3% and `IMG_SATURATED_HIGHLIGHTS` absent.
  - If cracks go white, lower `strength` first, not exposure: the obsidian needs exposure to keep its specular read.
- Obsidian must still reflect: give it a key or rim (`dramatic_rim`) and a wet basalt ground (`wet_surface`, low `base_color`) so the glow mirrors in puddles.
- Let the lava light the scene in Cycles (emissive meshes illuminate). Add one small 1500–1800 K area light inside the core only if the surroundings need more spill.
- **Embers:** a few dozen real 2–6 mm spheres with `B.material(embers, "emissive", temp_k=1500, strength=3)`.
  - Scatter them with GN Poisson (see `modeling.md` §4) above the crack zone.
  - Drift them upward with `B.key` plus an ADD Noise F-modifier. Bloom picks them up when they cross the ≥ 0.95 threshold.
- **Heat smoke:** a bounded domain above the subject, Principled Volume density 0.02–0.08 with the noise mask from §1 (anisotropy 0–0.3 for smoke), dark grey colour, lit from below by the lava. Use `volume_bounces` 1 here; keep it faint so the silhouette survives.
- Post: `B.compositor_post(bloom=0.12, bloom_threshold=1.0)`, `AgX - Punchy` or Medium High Contrast.

## 6. Headless physics

| Task | Call | Gotcha |
|---|---|---|
| Rigid body world | `bpy.ops.rigidbody.world_add()`; `rigidbody.object_add(type='ACTIVE'\|'PASSIVE')` acts on the active object | defaults: substeps 10, iterations 10, margin 0.04 |
| Bake all caches | `bpy.ops.ptcache.bake_all(bake=True)` | rigid body + cloth + softbody; `{'FINISHED'}` headless |
| Bake one cache | `with bpy.context.temp_override(scene=sc, active_object=o, point_cache=pc): bpy.ops.ptcache.bake(bake=True)` | |
| Rigid body → keys | record `matrix_world` per frame after the bake, `rigidbody.object_remove()` under `temp_override`, then key location and rotation | `bake_to_keyframes` crashes headless (poll fails) |
| GN simulation zone | `with temp_override(object=o, active_object=o, selected_objects=[o]): bpy.ops.object.simulation_nodes_cache_bake(selected=True)` | unbaked zones advance one step per `frame_set`: step frames in order or bake. `bake_target` defaults to `PACKED` |
| Disk cache | save the .blend first, never move it after | unsaved files silently fall back to memory |

**Rigid body stability**
- Overlap at frame 1 caused a 26 m/s explosion and fall-through. Space bodies by at least the margin.
- The ground is a thick `BOX` (top at z = 0), never a zero-thickness plane.
- Keep bodies ≥ 5–10 cm, or raise substeps to 30–60 and set margin ≤ 10% of the smallest dimension: 2 cm cubes tunnelled at defaults.
- Shapes: `BOX`/`SPHERE`/`CYLINDER` where possible, `CONVEX_HULL` for rocks, `MESH` only for passive concave colliders. Keep mass ratios < 1:100.
- Post-bake QA: `B.check_ground_contact_and_clipping(bodies)` and per-frame speed < 20 m/s.

**Cloth**
- Apply rotation and scale first: stiffness is per edge length. Put Cloth before Subsurf on a 40–80-division grid.
- Start the cloth ≥ `distance_min` + `thickness_outer` above colliders. Pin via `settings.vertex_group_mass = "Pin"`.
- Verified tablecloth: `quality=8`, `mass=0.15`, self-collision on, `distance_min=0.005` (40 frames, ~2 s bake).
- Self-collision costs about 2×; enable it only for folds that touch.
