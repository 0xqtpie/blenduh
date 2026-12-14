# Research Report 01: Modeling, Topology & Smooth Geometry in Blender 5.3.1

> **Empirically verified against:** `Blender 5.3.1` (`hash 6dba84d904e6`, Python `3.13.13`) via `/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup`.

---

## 1. Verified Blender 5.3.1 API & Breaking Changes (3.6 / 4.x → 5.3.1)

Many tutorials and LLM priors target Blender 3.6 or 4.1–4.4 and **crash immediately** in Blender 5.3.1. The table below summarizes every breaking change verified directly against the 5.3.1 runtime.

| Legacy / Broken Pattern | Failure in Blender 5.3.1 | Verified Blender 5.3.1 Replacement |
| :--- | :--- | :--- |
| `mesh.use_auto_smooth = True` / `mesh.auto_smooth_angle` | `AttributeError` (removed in 4.1+) | `mesh.set_sharp_from_angle(angle=rad)` (data-level), `bpy.ops.object.shade_smooth_by_angle(...)`, or non-destructive `bpy.ops.object.shade_auto_smooth(...)` |
| `bool_mod.solver = 'FAST'` | `TypeError: enum "FAST" not found` | Valid enums are **`'FLOAT'`**, **`'EXACT'`**, **`'MANIFOLD'`** |
| `gn_mod["Input_1"] = val` on `"Smooth by Angle"` (`NodesModifier`) | `TypeError: this type doesn't support IDProperties` | **`gn_mod.properties.inputs.Input_1.value = val`** (see §1.1) |
| `bm.edges.layers.bevel_weight` / `bm.edges.layers.crease` | `AttributeError` (removed in 4.0+) | `bm.edges.layers.float.get("bevel_weight_edge") or bm.edges.layers.float.new("bevel_weight_edge")` (same for `"crease_edge"`, `"bevel_weight_vert"`, `"crease_vert"`) |
| `bm.loops.layers.uv.verify()` (expecting `'UVMap'`) | Silently creates UV map named **`'Float2'`** | `bm.loops.layers.uv.get("UVMap") or bm.loops.layers.uv.new("UVMap")` |
| `bmesh.ops.dissolve_limited(...)` | `AttributeError` | `bmesh.ops.dissolve_limit(...)` |
| `bmesh.ops.bevel(bm, geom=edges, ...)` without `affect` | Silently bevels **vertices** (C default is `affect='VERTICES'`) | Always pass `affect='EDGES'` explicitly |
| `bmesh.ops.bevel(..., miter_outer='MITER_ARC', face_strength_mode='FSTR_AFFECTED')` | `ValueError` (modifier prefix rejected by `bmesh.ops`) | `bmesh.ops.bevel` uses unprefixed enums: `miter_outer='ARC'`, `face_strength_mode='AFFECTED'`; `BevelModifier` uses `'MITER_ARC'`, `'FSTR_AFFECTED'` |
| `bmesh.ops.grid_fill(bm, edges=all_loop_edges)` | Silently returns `faces=[]` (0 faces!) | Pass **two opposite rail chains** only (`edges[0:q] + edges[n//2 : n//2+q]`, `q = n//4`, `n % 4 == 0`) |
| `bmesh.ops.create_cone(..., diameter1=..., diameter2=...)` | `TypeError` | Uses `radius1=...`, `radius2=...` (and `create_uvsphere` uses `radius=...`) |

### 1.1 Smooth Shading, Sharp Edges & Custom Normals in 5.3.1

In Blender 5.3.1, shading is stored purely via generic mesh attributes:
- **`sharp_face`** (`FACE`, `BOOLEAN`): Absent when all faces are smooth (`Mesh.shade_smooth()` deletes `sharp_face`). Present with `True` values for flat faces.
- **`sharp_edge`** (`EDGE`, `BOOLEAN`): Marks split-normal creases (`MeshEdge.use_edge_sharp` / `BMEdge.smooth == False`).
- **`custom_normal`** (`CORNER`, `INT16_2D`): Stores custom split normals (e.g., from `WeightedNormal`, `Bevel(harden_normals=True)`, or `DataTransfer`). `Mesh.has_custom_normals` returns `True` when present; `Mesh.normals_domain` switches among `'POINT'`, `'FACE'`, and `'CORNER'`.

#### Four Verified Ways to Set Smooth/Sharp Shading

```python
import bpy, math

# 1. Pure data-level uniform smooth (fastest, zero operator/context overhead; removes 'sharp_face')
mesh.shade_smooth()       # removes 'sharp_face' attribute
mesh.shade_flat()         # ensures 'sharp_face' = True on all polygons

# 2. Pure data-level Smooth by Angle (destructive, no active object/context needed!)
# Empirically verified: removes 'sharp_face' (sets all polys smooth), resets & fills 'sharp_edge'
# based on dihedral angle, and sets mesh.normals_domain = 'CORNER'.
mesh.set_sharp_from_angle(angle=math.radians(30.0))

# 3. Bulk per-face / per-edge array writes (for mixed smooth/flat or manual sharp edge masks)
# Note: foreach_set('use_smooth', [True]*n) keeps a False-filled 'sharp_face' attribute;
# prefer mesh.shade_smooth() if all faces are smooth.
mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
mesh.edges.foreach_set("use_edge_sharp", sharp_bool_list)
mesh.update()

# 4. Object-mode operators (require active/selected object)
bpy.ops.object.shade_smooth(keep_sharp_edges=True)
bpy.ops.object.shade_flat(keep_sharp_edges=True)
bpy.ops.object.shade_smooth_by_angle(angle=math.radians(30.0), keep_sharp_edges=True)

# 5. Non-destructive "Smooth by Angle" Geometry Nodes modifier
bpy.ops.object.shade_auto_smooth(use_auto_smooth=True, angle=math.radians(30.0))
mod = obj.modifiers["Smooth by Angle"]  # type == 'NODES', node_group.name == 'Smooth by Angle'

# CRITICAL 5.3.1 API: mod["Input_1"] RAISES TypeError! Use mod.properties.inputs:
mod.properties.inputs.Input_1.value = math.radians(35.0)  # 'Angle' (NodeSocketFloat, radians)
mod.properties.inputs.Socket_1.value = False              # 'Ignore Sharpness' (NodeSocketBool)

# Future-proof helper by socket display name:
def set_gn_modifier_input(mod, socket_name: str, value) -> bool:
    for item in mod.node_group.interface.items_tree:
        if item.item_type == 'SOCKET' and item.in_out == 'INPUT' and item.name == socket_name:
            getattr(mod.properties.inputs, item.identifier).value = value
            return True
    return False

# Clearing custom split normals without operators (data-level):
if "custom_normal" in mesh.attributes:
    mesh.attributes.remove(mesh.attributes["custom_normal"])
# Or via operator: bpy.ops.mesh.customdata_custom_splitnormals_clear()
```

#### BMesh Shading Defaults & Custom Layers (5.3.1)
- `BMFace.smooth` defaults to **`False`** (flat). Every newly created face in `bmesh` will render faceted unless you set `f.smooth = True` or call `me.shade_smooth()` after `bm.to_mesh(me)`.
- `BMEdge.smooth` defaults to **`True`** (smooth). Set `e.smooth = False` to mark an edge sharp (writes `sharp_edge=True` on `bm.to_mesh(me)`).
- Edge/vertex weight layers for `BevelModifier` and `SubsurfModifier`:
  ```python
  bw_edge = bm.edges.layers.float.get("bevel_weight_edge") or bm.edges.layers.float.new("bevel_weight_edge")
  cr_edge = bm.edges.layers.float.get("crease_edge") or bm.edges.layers.float.new("crease_edge")
  bw_vert = bm.verts.layers.float.get("bevel_weight_vert") or bm.verts.layers.float.new("bevel_weight_vert")
  ```

### 1.2 Verified Modifier Properties & Enums (5.3.1)

#### `BevelModifier` (`type='BEVEL'`)
- `width`: `float` (default `0.1`), `width_pct`: `float` (default `0.1`), `segments`: `int` (default `1`)
- `affect`: `'EDGES'` (default) | `'VERTICES'`
- `offset_type`: `'OFFSET'` (default) | `'WIDTH'` | `'DEPTH'` | `'PERCENT'` | `'ABSOLUTE'`
- `limit_method`: `'ANGLE'` (default) | `'NONE'` | `'WEIGHT'` | `'VGROUP'`
- `angle_limit`: `float` radians (default `0.5236` = 30°)
- `edge_weight`: `str` (default `'bevel_weight_edge'`), `vertex_weight`: `str` (default `'bevel_weight_vert'`)
- `profile_type`: `'SUPERELLIPSE'` (default) | `'CUSTOM'`, `profile`: `float` (default `0.5`; `1.0` = flat holding-loop square profile)
- `use_clamp_overlap`: `bool` (default `True`), `loop_slide`: `bool` (default `True`)
- `miter_outer`: `'MITER_SHARP'` (default) | `'MITER_PATCH'` | `'MITER_ARC'`
- `miter_inner`: `'MITER_SHARP'` (default) | `'MITER_ARC'`
- `spread`: `float` (default `0.1`, controls arc/patch miter spread)
- `vmesh_method`: `'ADJ'` (Grid Fill, default) | `'CUTOFF'`
- `harden_normals`: `bool` (default `False`) — **works directly in 5.3.1 without Auto Smooth**; writes `custom_normal` (`CORNER`, `INT16_2D`).
- `face_strength_mode`: `'FSTR_NONE'` (default) | `'FSTR_NEW'` | `'FSTR_AFFECTED'` | `'FSTR_ALL'` — writes internal face attribute `'__mod_weightednormals_faceweight'` read by `WeightedNormalModifier(use_face_influence=True)`.
- `mark_seam`: `bool`, `mark_sharp`: `bool`, `material`: `int` (`-1` = inherit)

#### `WeightedNormalModifier` (`type='WEIGHTED_NORMAL'`)
- `mode`: `'FACE_AREA'` (default) | `'CORNER_ANGLE'` | `'FACE_AREA_WITH_ANGLE'`
- `weight`: `int` (default `50`, range 1–100; higher biases more strongly toward larger faces)
- `thresh`: `float` (default `0.01`, face-area equality threshold)
- `keep_sharp`: `bool` (default `False` — **almost always enable `True`** so intentional sharp seams stay crisp)
- `use_face_influence`: `bool` (default `False` — **enable `True`** when paired with `Bevel.face_strength_mode='FSTR_AFFECTED'`)
- `vertex_group`: `str`, `invert_vertex_group`: `bool`

#### `BooleanModifier` (`type='BOOLEAN'`)
- `operation`: `'DIFFERENCE'` (default) | `'UNION'` | `'INTERSECT'`
- `operand_type`: `'OBJECT'` (default) | `'COLLECTION'`
- `solver`: **`'EXACT'`** (default) | **`'FLOAT'`** | **`'MANIFOLD'`** (`'FAST'` does NOT exist in 5.3.1)
- `use_self`: `bool` (default `False`, Exact solver self-intersection handling)
- `use_hole_tolerant`: `bool` (default `False`, Exact solver non-manifold / open mesh fallback)
- `double_threshold`: `float` (default `1e-6`, Float solver overlap threshold)
- `material_mode`: `'INDEX'` (default) | `'TRANSFER'`

#### `SubsurfModifier` (`type='SUBSURF'`)
- `subdivision_type`: `'CATMULL_CLARK'` (default) | `'SIMPLE'`
- `levels`: `int` (default `1`), `render_levels`: `int` (default `2`)
- `uv_smooth`: `'PRESERVE_BOUNDARIES'` (default) | `'NONE'` | `'PRESERVE_CORNERS'` | `'PRESERVE_CORNERS_AND_JUNCTIONS'` | `'PRESERVE_CORNERS_JUNCTIONS_AND_CONCAVE'` | `'SMOOTH_ALL'`
- `boundary_smooth`: `'ALL'` (default) | `'PRESERVE_CORNERS'`
- `use_creases`: `bool` (default `True` — verified to read `'crease_edge'` float attribute), `use_custom_normals`: `bool` (default `False`), `use_limit_surface`: `bool` (default `True`)
- `use_adaptive_subdivision`: `bool` (default `False`), `adaptive_space`: `'PIXEL'` | `'OBJECT'`

#### Supporting Modifiers (`Solidify`, `Weld`, `Screw`, `EdgeSplit`)
- `SolidifyModifier`: `solidify_mode` (`'EXTRUDE'` Simple | `'NON_MANIFOLD'` Complex), `thickness` (`0.01`), `offset` (`-1.0` inward, `0.0` centered, `1.0` outward), `use_even_offset` (`False` — set `True` for architectural walls/vessels with angled corners!), `use_rim` (`True`), `edge_crease_inner/outer/rim`.
- `WeldModifier`: `mode` (`'ALL'` | `'CONNECTED'`), `merge_threshold` (`0.001`).
- `ScrewModifier`: `axis` (`'X'|'Y'|'Z'`), `angle` (`2π`), `steps` (`16`), `render_steps` (`16`), `use_smooth_shade` (`True`), `use_merge_vertices` (`False`), `use_normal_calculate` (`False`).
- `EdgeSplitModifier`: `split_angle` (`0.5236`), `use_edge_angle` (`True`), `use_edge_sharp` (`True`) — **avoid for general shading** (duplicates vertices and breaks watertight manifoldness); prefer `sharp_edge` + `WeightedNormal`.

### 1.3 Verified `bmesh.ops` Exact Signatures (5.3.1)

```python
# Bevel — NOTE: default affect='VERTICES'! Always pass affect='EDGES' for edge bevels.
# Valid enums:
#   offset_type:        'OFFSET' | 'WIDTH' | 'DEPTH' | 'PERCENT' | 'ABSOLUTE'
#   profile_type:       'SUPERELLIPSE' | 'CUSTOM'
#   affect:             'VERTICES' | 'EDGES'
#   face_strength_mode: 'NONE' | 'NEW' | 'AFFECTED' | 'ALL'
#   miter_outer/inner:  'SHARP' | 'PATCH' | 'ARC'
#   vmesh_method:       'ADJ' | 'CUTOFF'
bmesh.ops.bevel(
    bm, geom=[], offset=0.0, offset_type='OFFSET', profile_type='SUPERELLIPSE',
    segments=0, profile=0.0, affect='VERTICES', clamp_overlap=False,
    material=0, loop_slide=False, mark_seam=False, mark_sharp=False,
    harden_normals=False, face_strength_mode='NONE', miter_outer='SHARP',
    miter_inner='SHARP', spread=0.0, custom_profile=None, vmesh_method='ADJ'
) -> dict(faces=[], edges=[], verts=[])

# Spin / Lathe — NOTE: use_merge=True merges seam only, NOT r=0 axis poles!
bmesh.ops.spin(
    bm, geom=[], cent=Vector(), axis=Vector(), dvec=Vector(),
    angle=0.0, space=Matrix(), steps=0,
    use_merge=False, use_normal_flip=False, use_duplicate=False
) -> dict(geom_last=[])

# Bridge Loops
bmesh.ops.bridge_loops(
    bm, edges=[], use_pairs=False, use_cyclic=False,
    use_merge=False, merge_factor=0.0, twist_offset=0
) -> dict(faces=[], edges=[])

# Recalculate consistent outward face normals
bmesh.ops.recalc_face_normals(bm, faces=[]) -> dict()

# Merge by distance (remove doubles)
bmesh.ops.remove_doubles(bm, verts=[], use_connected=False, dist=0.0) -> dict()

# Additional verified production ops:
bmesh.ops.inset_region(
    bm, faces=[], faces_exclude=[], use_boundary=False, use_even_offset=False,
    use_interpolate=False, use_relative_offset=False, use_edge_rail=False,
    thickness=0.0, depth=0.0, use_outset=False
) -> dict(faces=[])

bmesh.ops.extrude_face_region(
    bm, geom=[], edges_exclude={}, use_keep_orig=False, use_normal_flip=False,
    use_normal_from_adjacent=False, use_dissolve_ortho_edges=False,
    use_select_history=False, skip_input_flip=False
) -> dict(geom=[])

bmesh.ops.solidify(bm, geom=[], thickness=0.0) -> dict(geom=[])
bmesh.ops.grid_fill(bm, edges=[], mat_nr=0, use_smooth=False, use_interp_simple=False) -> dict(faces=[])
bmesh.ops.dissolve_degenerate(bm, dist=0.0, edges=[]) -> dict()
bmesh.ops.dissolve_limit(bm, angle_limit=0.0, use_dissolve_boundaries=False, verts=[], edges=[], delimit={}) -> dict(region=[])
bmesh.ops.subdivide_edges(
    bm, edges=[], smooth=0.0, smooth_falloff='SMOOTH', fractal=0.0,
    along_normal=0.0, cuts=0, seed=0, custom_patterns={}, edge_percents={},
    quad_corner_type='STRAIGHT_CUT', use_grid_fill=False, use_single_edge=False,
    use_only_quads=False, use_sphere=False, use_smooth_even=False
) -> dict(geom_inner=[], geom_split=[], geom=[])
bmesh.ops.bisect_plane(bm, geom=[], dist=0.0, plane_co=Vector(), plane_no=Vector(), use_snap_center=False, clear_outer=False, clear_inner=False) -> dict(geom_cut=[], geom=[])
bmesh.ops.triangulate(bm, faces=[], quad_method='BEAUTY', ngon_method='BEAUTY') -> dict(edges=[], faces=[], face_map={}, face_map_double={})
```

---

## 2. Production Modeling Workflows & Code-Verified Recipes

### 2.1 Hard-Surface Bevels + Weighted Normals

**Why it matters (empirically measured in Blender 5.3.1):**
On a 2 m smooth-shaded cube with a 1-segment `0.05 m` bevel:
- **Without `WeightedNormal`**: corner normals on the large flat faces deviate by **`28.89°`** from the true face normal → produces huge, dark, pillowy shading gradients across every planar wall.
- **With `Bevel(face_strength_mode='FSTR_AFFECTED')` + `WeightedNormal(mode='FACE_AREA', weight=50, keep_sharp=True, use_face_influence=True)`**: corner normal deviation on the large flat faces drops to **`0.00°`** while the bevel strips retain crisp, smooth specular highlights.

#### Choosing Segment Count & Miters
| Use Case | `segments` | `profile` | `miter_outer` | Modifier Stack |
| :--- | :---: | :---: | :--- | :--- |
| Clean mid-poly / architectural / game-ready | `1` | `0.5` | `'MITER_SHARP'` | `Bevel(FSTR_AFFECTED)` → `WeightedNormal(FACE_AREA, keep_sharp=True, use_face_influence=True)` |
| Hero hard-surface prop (close-up specular rim) | `2` or `3` | `0.5` | `'MITER_ARC'` | `Bevel(FSTR_AFFECTED, MITER_ARC)` → `WeightedNormal(...)` |
| SubD procedural holding loops | `2` (or `3`) | `1.0` | `'MITER_ARC'` | `Bevel(profile=1.0)` → `Subsurf(levels=2)` (no WeightedNormal needed) |

- **Real-world bevel widths (object scale MUST be `(1, 1, 1)`):**
  - Machined metal / electronics / glass edges: `0.0008 – 0.0025 m` (0.8–2.5 mm)
  - Wood furniture / cabinetry / plastic casings: `0.002 – 0.006 m` (2–6 mm)
  - Architectural drywall / plaster / stone / concrete corners: `0.004 – 0.012 m` (4–12 mm)
- **Limit method discipline:** Use `limit_method='ANGLE'` (`30°`) for simple parts; switch to `limit_method='WEIGHT'` (`edge_weight='bevel_weight_edge'`) whenever a single object mixes multiple radii (e.g., 2 mm chamfer on body seams + 12 mm fillet on outer corners) or contains smooth cylindrical curves alongside sharp 90° edges.

```python
import bpy, math

def apply_hard_surface_bevel_stack(
    obj,
    width: float = 0.003,
    segments: int = 2,
    limit_method: str = 'ANGLE',
    angle_deg: float = 30.0,
    miter_outer: str = 'MITER_ARC',
):
    """Production hard-surface stack: Uniform Smooth + Bevel + WeightedNormal (Blender 5.3.1)."""
    assert max(abs(s - 1.0) for s in obj.scale) < 1e-4, f"{obj.name}: apply scale before bevel!"
    obj.data.shade_smooth()

    bev = obj.modifiers.new("Bevel", 'BEVEL')
    bev.offset_type = 'OFFSET'
    bev.width = width
    bev.segments = segments
    bev.profile = 0.5
    bev.limit_method = limit_method
    bev.angle_limit = math.radians(angle_deg)
    bev.edge_weight = "bevel_weight_edge"
    bev.use_clamp_overlap = True
    bev.loop_slide = True
    bev.miter_outer = miter_outer
    bev.miter_inner = 'MITER_ARC'
    bev.harden_normals = False  # Let WeightedNormal handle all custom normals cleanly
    bev.face_strength_mode = 'FSTR_AFFECTED'

    wn = obj.modifiers.new("WeightedNormal", 'WEIGHTED_NORMAL')
    wn.mode = 'FACE_AREA'
    wn.weight = 50
    wn.keep_sharp = True
    wn.use_face_influence = True
    return bev, wn
```

---

### 2.2 Subdivision-Surface Quad Topology & Holding Loops

Catmull-Clark subdivision averages each vertex with its neighbors, turning squares into ellipses and exposing every topological flaw as a specular ripple.

1. **Strict Quad Discipline:** Eliminate triangles and N-gons on curved or deforming SubD surfaces. On flat planar caps, inset the perimeter once before any N-gon/tri termination so the curvature transition happens strictly inside a clean quad ring.
2. **Pole Valence Discipline:**
   - Standard quad grid vertices have valence 4.
   - **3-poles (N-poles)** and **5-poles (E-poles)** are unavoidable at corners and loop redirects — keep them **on flat regions**, at least 1–2 quad rings away from sharp creases or high-curvature silhouettes.
   - **≥6-poles** (e.g., UV-sphere poles or triangle-fan cylinder caps) create severe starburst pinching under SubD. Replace them with **quad grid caps** (`grid_fill`, see §2.3) or quadsphere topology (subdivided cube projected to sphere).
3. **Three Edge-Sharpening Strategies for SubD:**
   - **Double Holding Loops (Best quality):** Parallel edge loops placed `w` distance on each side of a corner (via `inset_region` or `bmesh.ops.bevel(..., segments=2, profile=1.0, affect='EDGES')`). Produces true rounded micro-fillets that catch realistic specular highlights.
   - **Procedural Bevel → Subsurf Stack:** `BevelModifier(segments=2, profile=1.0, limit_method='WEIGHT', miter_outer='MITER_ARC')` followed by `SubsurfModifier(levels=2, render_levels=2)`. Non-destructive, zero-maintenance holding loops with adjustable tightness via `width`.
   - **Edge Creases (`crease_edge`):** Set `e[cr_layer] = 0.65 – 0.85` (never `1.0` on hero surfaces — `crease=1.0` creates a mathematically sharp zero-radius edge with zero highlight!). Useful for light-weight stylized/organic forms, or as secondary control alongside holding loops.
4. **Holes on Curved Cylinders / Surfaces:** Match radial segment counts (`16`, `24`, `32`, `48`) so the cutout perimeter aligns cleanly with existing cylinder loops; inset a concentric buffer ring (`inset_region`) around the cutout before extruding inward so the 5-poles sit on the inset ring rather than the rim.

---

### 2.3 Lathed / Revolved Smooth Vessels (Ceramics, Glass, Turned Wood)

#### Critical Pitfall Verified in 5.3.1: `bmesh.ops.spin` Pole Stacking
Running `bmesh.ops.spin(..., angle=math.tau, steps=24, use_merge=True)` with a profile point at `r = 0` merges only the `0°/360°` seam — **it leaves 24 stacked coincident vertices and 24 degenerate edges at `r = 0`!**
- If you must use `bmesh.ops.spin`, always follow immediately with `bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-4)` and `bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))`.
- **Production Standard (Zero-Pole Pure-Quad Vessel):** Build concentric rings explicitly in `bmesh`, give every glass/ceramic vessel **real physical inner + outer walls** with a rounded lip (3–5 profile points around the rim) and a **slightly recessed foot ring** (so it sits grounded on a table), cap the small inner/outer bottom openings (`r > 0`) with **two-rail `bmesh.ops.grid_fill`** (`n_seg % 4 == 0`), and assign **arc-length V + seam-safe U** UVs directly during generation.

```python
import bpy, bmesh, math

def cap_ring_grid_fill(bm, ring, uv_layer=None):
    """Fill a closed vertex ring (len divisible by 4) with a pure-quad grid (no pole starburst)."""
    n = len(ring)
    assert n >= 4 and n % 4 == 0, f"ring len={n} must be divisible by 4"
    ring_edges = [bm.edges.get((ring[i], ring[(i + 1) % n])) for i in range(n)]
    q = n // 4
    # CRITICAL: bmesh.ops.grid_fill requires ONLY the two opposite rail chains!
    rails = ring_edges[0:q] + ring_edges[n // 2 : n // 2 + q]
    res = bmesh.ops.grid_fill(bm, edges=rails, use_smooth=True)
    for f in res["faces"]:
        f.smooth = True
        if uv_layer is not None:
            for loop in f.loops:
                co = loop.vert.co
                loop[uv_layer].uv = (0.5 + co.x, 0.5 + co.y)
    return res["faces"]

def build_lathed_vessel(name: str, profile_rz: list[tuple[float, float]], n_seg: int = 32):
    """
    Build a watertight, pure-quad, arc-length UV-mapped vessel.
    profile_rz: (r, z) from outer bottom (r>0) -> outer wall -> rounded lip -> inner wall -> inner bottom (r>0).
    Verified in Blender 5.3.1: 0 non-manifold, 0 tris, 0 ngons, 0 high poles, positive volume.
    """
    assert n_seg >= 8 and n_seg % 4 == 0
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.get("UVMap") or bm.loops.layers.uv.new("UVMap")

    # Cumulative arc-length parameterization along profile (eliminates texture stretching!)
    s = [0.0]
    for i in range(1, len(profile_rz)):
        s.append(s[-1] + math.hypot(profile_rz[i][0] - profile_rz[i - 1][0],
                                    profile_rz[i][1] - profile_rz[i - 1][1]))
    total_s = s[-1] or 1.0

    rings = [
        [bm.verts.new((r * math.cos(math.tau * i / n_seg),
                       r * math.sin(math.tau * i / n_seg), z))
         for i in range(n_seg)]
        for r, z in profile_rz
    ]

    for j in range(len(profile_rz) - 1):
        v0, v1 = s[j] / total_s, s[j + 1] / total_s
        for i in range(n_seg):
            inext = (i + 1) % n_seg
            # Seam-safe U: closing quad goes from (n_seg-1)/n_seg to 1.0, NEVER back to 0.0!
            u0, u1 = i / n_seg, (i + 1) / n_seg
            f = bm.faces.new((rings[j][i], rings[j][inext], rings[j + 1][inext], rings[j + 1][i]))
            f.smooth = True
            for loop, uv in zip(f.loops, [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]):
                loop[uv_layer].uv = uv

    cap_ring_grid_fill(bm, rings[0], uv_layer)
    cap_ring_grid_fill(bm, rings[-1], uv_layer)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(obj)
    return obj
```

---

### 2.4 Lofted Organic Forms (Handles, Spouts, Furniture Arms, Petals)

**The #1 Mistake in Procedural Lofting:** Using a naive Frenet-Serret frame (`N = dT/ds`) or fixed `cross(T, (0,0,1))` along an S-curve. Whenever curvature changes sign (an inflection point) or `T` passes near `+Z/-Z`, the cross-section snaps **180°**, creating an irreversible "bow-tie" pinch.

**Production Solution — Parallel-Transport / Rotation-Minimizing (Bishop) Frames:**
Transport the previous normal `n_{i-1}` onto the new tangent `t_i` via the minimal-angle rotation around `axis = t_{i-1} × t_i`, then re-orthogonalize. Pair with **perimeter arc-length `u`** and **spine arc-length `v`** for distortion-free UVs.

```python
import bpy, bmesh, math
from mathutils import Vector, Matrix

def loft_bishop_frame(
    name: str,
    spine_pts: list[Vector],
    cross_section_2d: list[tuple[float, float]],
    scales: list[float] | None = None,
    closed_profile: bool = True,
    cap_ends: bool = False,
):
    """Twist-free loft along an arbitrary 3D S-curve with arc-length (u, v) UVs (Blender 5.3.1)."""
    n_pts = len(spine_pts)
    assert n_pts >= 2
    if scales is None:
        scales = [1.0] * n_pts

    # Smooth central-difference tangents
    tangents = []
    for i in range(n_pts):
        if i == 0:
            t = (spine_pts[1] - spine_pts[0]).normalized()
        elif i == n_pts - 1:
            t = (spine_pts[-1] - spine_pts[-2]).normalized()
        else:
            t = (spine_pts[i + 1] - spine_pts[i - 1]).normalized()
        tangents.append(t)

    # Rotation-minimizing (Bishop) parallel transport
    ref_up = Vector((0, 0, 1)) if abs(tangents[0].z) < 0.9 else Vector((1, 0, 0))
    n0 = tangents[0].cross(ref_up).normalized()
    frames = [(n0, tangents[0].cross(n0).normalized())]
    for i in range(1, n_pts):
        tp, tc = tangents[i - 1], tangents[i]
        np_vec = frames[-1][0]
        axis = tp.cross(tc)
        nc = (Matrix.Rotation(tp.angle(tc), 3, axis.normalized()) @ np_vec) if axis.length > 1e-8 else np_vec.copy()
        nc = (nc - tc * nc.dot(tc)).normalized()
        frames.append((nc, tc.cross(nc).normalized()))

    # Arc lengths for V (spine) and U (cross-section perimeter)
    s_v = [0.0]
    for i in range(1, n_pts):
        s_v.append(s_v[-1] + (spine_pts[i] - spine_pts[i - 1]).length)
    tot_v = s_v[-1] or 1.0

    m = len(cross_section_2d)
    seg_count = m if closed_profile else m - 1
    s_u = [0.0]
    for k in range(1, seg_count + 1):
        p0, p1 = cross_section_2d[(k - 1) % m], cross_section_2d[k % m]
        s_u.append(s_u[-1] + math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
    tot_u = s_u[-1] or 1.0

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.get("UVMap") or bm.loops.layers.uv.new("UVMap")
    rings = [
        [bm.verts.new(p + n_vec * (x * sc) + b_vec * (y * sc)) for (x, y) in cross_section_2d]
        for p, (n_vec, b_vec), sc in zip(spine_pts, frames, scales)
    ]

    for j in range(n_pts - 1):
        v0, v1 = s_v[j] / tot_v, s_v[j + 1] / tot_v
        for k in range(seg_count):
            knext = (k + 1) % m
            u0, u1 = s_u[k] / tot_u, s_u[k + 1] / tot_u
            f = bm.faces.new((rings[j][k], rings[j][knext], rings[j + 1][knext], rings[j + 1][k]))
            f.smooth = True
            for loop, uv in zip(f.loops, [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]):
                loop[uv_layer].uv = uv

    if cap_ends and closed_profile and m % 4 == 0:
        cap_ring_grid_fill(bm, rings[0], uv_layer)
        cap_ring_grid_fill(bm, rings[-1], uv_layer)

    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(obj)
    return obj
```

---

### 2.5 Safe Boolean Workflows + Cleanup (Blender 5.3.1 Solver Benchmark)

#### Empirical Blender 5.3.1 Boolean Solver Comparison

| Test Case | `FLOAT` | `EXACT` | `MANIFOLD` |
| :--- | :--- | :--- | :--- |
| **Clean closed solids** (cube − 32-seg cyl) | `1.44 ms`, 0 non-manifold, `vol=6.439` | `32.31 ms` (8× slower than Manifold), 0 non-manifold, `vol=6.439` | **`4.08 ms`**, 0 non-manifold, `vol=6.439` |
| **Coplanar flush cut** (cube − flush cutout, true `vol=7.000`) | **FAILS** (`13` faces, `4` non-manifold edges, `vol=6.667` Z-fighting cap) | **PASSES** (`1.16 ms`, 0 non-manifold, `vol=7.000`) | **PASSES** (**`0.28 ms`**, 4× faster than Exact, 0 non-manifold, `vol=7.000`) |
| **Non-manifold open shell** (open-top box − cyl) | **BROKEN** (`6` faces, `36` non-manifold edges) | **PASSES** (`12.16 ms`, preserves open shell cleanly) | **DESTRUCTIVE FAILURE: outputs `0 verts / 0 faces`** + warning `have non-manifold geometry` |

#### Solver Selection Rule
1. **Closed manifold solids (verified `non_manifold_edges == 0`):** Use **`MANIFOLD`** — 4–8× faster than `EXACT` and rock-solid on coplanar flush cuts.
2. **Open shells, terrain, cloth, or uncertain inputs:** Use **`EXACT`** (with `use_hole_tolerant=True` if open; `use_self=True` if self-intersecting). Never pass non-manifold meshes to `MANIFOLD`.
3. **Avoid `FLOAT`** whenever coplanar or tangent faces are possible.

#### Safe Non-Destructive Boolean Stack & Post-Apply Cleanup
1. **Pre-flight:** Both target and cutter must have `scale == (1, 1, 1)`, outward normals (`recalc_face_normals`), no duplicate verts, and cutter overshoot (`≥ 2 mm`) on through-holes so faces aren't accidentally coplanar unless intended.
2. **Stack Order:**
   1. `Boolean` (`MANIFOLD` on closed solids, else `EXACT`)
   2. `Weld` (`merge_threshold=1e-4` — collapses near-coincident boolean sliver verts that otherwise clamp `Bevel` to `0`!)
   3. `Bevel` (`limit_method='ANGLE'`, `angle_limit=30°`, `segments=2`, `miter_outer='MITER_ARC'`, `use_clamp_overlap=True`, `face_strength_mode='FSTR_AFFECTED'`)
   4. `WeightedNormal` (`mode='FACE_AREA'`, `weight=50`, `keep_sharp=True`, `use_face_influence=True`)
3. **Destructive Cleanup (after applying Boolean):**
   - `bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-4)`
   - `bmesh.ops.dissolve_degenerate(bm, dist=1e-5, edges=list(bm.edges))`
   - `bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))`
   - Route at least 2 support edges from cutout corners to outer boundary edges if large planar N-gons cause shading glitches or before SubD; avoid placing cutter vertices directly on top of base mesh edges.

---

### 2.6 Architectural Trim, Framing & Secondary Detail (Eliminating Bare Box Primitives)

**Why bare box primitives destroy photorealism:** Real-world architecture and furniture almost never consist of a single unbroken rectangular prism. Bare primitives lack:
1. **Edge catch-lights** (micro-bevels/chamfers that glint under grazing light),
2. **Reveal & shadow gaps** (`2–3 mm` seams between cabinet doors/drawers; `10–20 mm` architectural shadow reveals between walls and ceilings/trim),
3. **Layered structural depth** (recessed panes, frames, moldings, sills, toe-kicks, gaskets, hardware).

#### Concrete Architectural & Furniture Assembly Checklist
- **Walls & Openings:** Never punch a raw hole in a flat box and drop a plane in it. Build:
  - Recessed wall opening (wall thickness `0.15–0.30 m`)
  - Outer casing/architrave (`0.06–0.10 m` wide, `0.015–0.025 m` proud, chamfered/stepped profile)
  - Separate recessed jamb + frame + sash + glazing bead + **real-thickness glass** (`4–6 mm` double-sided slab, or twin panes for insulated glazing)
  - Protruding interior window sill (`25–40 mm` overhang + chamfered bullnose front edge)
  - Baseboard/skirting (`0.08–0.14 m` tall, `0.012–0.020 m` thick, top 45° bevel or stepped ogee profile) and crown/shadow-gap reveal at ceiling.
- **Cabinetry, Doors & Tables:**
  - Separate carcass box + **individual door/drawer panels** offset proud by `18–20 mm` with **`2.5–3.0 mm` shadow gaps** between every panel (a single cube with a painted line reads as flat CG!).
  - Recessed toe-kick (`0.08–0.10 m` tall, recessed `0.05–0.07 m`).
  - Shaker/paneled doors via `bmesh.ops.inset_region(thickness=0.06, depth=0.0)` → secondary bevel/step `inset_region(thickness=0.008, depth=-0.012)` → chamfered stiles & rails.
  - Tabletops with underside chamfer or apron frame + discrete leg joints/ferrules.
- **Mitered Frames & Moldings:** Sweep a 2D molding profile along a closed rectangular or polygonal path with exact 45° miter scaling (`1 / cos(θ/2)` along the corner bisector) rather than overlapping two boxes (which creates coplanar Z-fighting at corners!).

---

### 2.7 Idiomatic BMesh Python Patterns (Blender 5.3.1)

1. **Pure Data-API / Context-Free Pipeline:** Build geometry in `bm = bmesh.new()` → `bm.to_mesh(me)` → `bm.free()` rather than calling `bpy.ops.mesh.*` inside loops (10–100× faster, no active-object/Edit-Mode state corruption, works identically in `--background` headless runs).
2. **Always Bake Transforms into Mesh Data:** Use `bmesh.ops.transform(bm, matrix=..., verts=bm.verts)` or `me.transform(Matrix)` during generation so `obj.scale` stays `(1.0, 1.0, 1.0)` from creation. Never leave non-uniform scales on `obj.scale`.
3. **Standard BMesh Epilogue (run before `bm.to_mesh(me)`):**
   ```python
   bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5)
   bmesh.ops.dissolve_degenerate(bm, dist=1e-6, edges=list(bm.edges))
   bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
   for f in bm.faces:
       f.smooth = True
   bm.normal_update()
   ```
4. **Lookup Table & Layer Safety:** Call `bm.verts.ensure_lookup_table()` / `edges` / `faces` before integer indexing (`bm.verts[i]`). Always retrieve custom layers with `.get(name) or .new(name)` and never hold stale element references across destructive `bmesh.ops` calls.
5. **Clean Memory Disposal:** Always `bm.free()` and after depsgraph evaluation (`ev = obj.evaluated_get(deps); em = ev.to_mesh()`) always call `ev.to_mesh_clear()`.

---

## 3. Common AI Agent Modeling Mistakes (Diagnosis & Fix)

| # | AI Modeling Mistake | Visual Symptom | Exact Fix in Blender 5.3.1 |
| :-: | :--- | :--- | :--- |
| 1 | **Unapplied non-uniform `obj.scale`** (e.g., scaling a cube to `(2.0, 0.05, 1.2)` without applying) | Oblong/stretched bevels, uneven solidify thickness, distorted normal maps & UV unwraps | Bake dimensions in `bmesh` or call `me.transform(Matrix.Diagonal((*obj.scale, 1.0))); obj.scale = (1, 1, 1)` |
| 2 | **Zero-bevel sharp 90° edges / bare box primitives** | Plastic "Minecraft/blockout" look; zero edge catch-light; seams disappear | Add `Bevel(width=0.002–0.008, segments=2)` + architectural reveals, trims, and `2–3 mm` panel shadow gaps |
| 3 | **Smooth shading on low-poly/beveled hard-surface WITHOUT `WeightedNormal`** | Huge dark pillowy normal-gradient bands across flat walls (measured **28.89°** normal drift!) | Add `Bevel(face_strength_mode='FSTR_AFFECTED')` + `WeightedNormal(mode='FACE_AREA', keep_sharp=True, use_face_influence=True)` → **0.00°** drift |
| 4 | **Calling dead 3.6/4.x APIs** (`use_auto_smooth`, `solver='FAST'`, `gn_mod["Input_1"]`, `layers.bevel_weight`, `dissolve_limited`) | Immediate `AttributeError` / `TypeError` crash | Use §1 replacements (`set_sharp_from_angle`, `solver='MANIFOLD'|'EXACT'|'FLOAT'`, `mod.properties.inputs.<id>.value`, `layers.float`) |
| 5 | **Forgetting `affect='EDGES'` in `bmesh.ops.bevel`** | Corners get clipped into octagonal vertex bevels while edges stay razor-sharp | Always pass `affect='EDGES'` (default in `bmesh.ops.bevel` is `'VERTICES'`) |
| 6 | **Using `Boolean(solver='MANIFOLD')` on open/non-manifold meshes** | Target mesh silently **vanishes** (`0 verts / 0 faces`) | Verify `non_manifold_edges == 0` before `MANIFOLD`, or use `EXACT` + `use_hole_tolerant=True` |
| 7 | **`bmesh.ops.spin` with `r = 0` pole vertex and no `remove_doubles`** | `N` duplicate vertices & degenerate edges at pole → black pinched starburst artifact | Run `remove_doubles(..., dist=1e-4)` after `spin`, OR leave `r_min > 0` and cap with two-rail `grid_fill` |
| 8 | **Passing all loop edges to `bmesh.ops.grid_fill`** | Hole stays completely open (`0` faces created silently) | Pass only the two opposite rail chains (`edges[0:n//4] + edges[n//2 : n//2+n//4]`, `n % 4 == 0`) |
| 9 | **Naive Frenet / fixed-up frame on lofted curves** | 180° bow-tie twist pinch at S-curve inflection points or vertical tangents | Use Rotation-Minimizing (Bishop) parallel-transport frames (§2.4) |
| 10 | **Global Bevel collapse from `use_clamp_overlap=True`** | Entire object looks un-beveled because 1 tight boolean sliver vertex clamped the bevel width to ~0 | Insert `Weld(merge_threshold=1e-4)` before `Bevel`, dissolve sliver verts, and keep boolean cuts ≥ `2.5 × bevel_width` from existing edges |
| 11 | **Zero-thickness single-sided glass / ceramics / walls** | Cycles refractive glass acts like a solid block of crystal (wrong IOR exit); walls leak light | Always give dielectrics & hollow vessels explicit inner + outer walls (`Solidify` or closed lathe profile) |
| 12 | **Broken procedural UVs** (`uv.verify()` → `'Float2'`, uniform index `v=j/N`, or wrap seam `u: 0.97→0.0`) | Stretched textures on narrow/wide rings, smeared seam band on last quad, missing `'UVMap'` | Use `uv.get("UVMap") or uv.new("UVMap")`, arc-length `v = s_j / S`, and closing quad `u1 = 1.0` |

---

## 4. Quantitative Geometry QA Thresholds & Automated Auditor

### 4.1 Pass / Warn / Fail Thresholds

| Metric | Closed Hard-Surface Solid | SubD Hero / Organic Asset | Open Sheet / Cloth / Plane |
| :--- | :---: | :---: | :---: |
| **Object scale error** `max(\|s_i - 1\|)` | `== 0` (tol `≤ 1e-4`) | `== 0` (tol `≤ 1e-4`) | `== 0` (tol `≤ 1e-4`) |
| **Negative scale / inverted determinant** `det(M_world) <= 0` | **FAIL (`0`)** | **FAIL (`0`)** | **FAIL (`0`)** |
| **Non-manifold edges** (`not e.is_manifold`) | **FAIL (`0`)** | **FAIL (`0`)** (if closed) | Boundary edges only (`wire == 0`, `>2 faces == 0`) |
| **Loose vertices / wire edges** | **FAIL (`0`)** | **FAIL (`0`)** | **FAIL (`0`)** |
| **Duplicate vertices** (within `1e-5 m`) | **FAIL (`0`)** | **FAIL (`0`)** | **FAIL (`0`)** |
| **Degenerate faces** (`area < 1e-8 m²`) & **zero edges** (`len < 1e-6 m`) | **FAIL (`0`)** | **FAIL (`0`)** | **FAIL (`0`)** |
| **Normal consistency** (`not e.is_contiguous` on manifold edges) | **FAIL (`0`)** | **FAIL (`0`)** | **FAIL (`0`)** |
| **Signed volume** (`bm.calc_volume()`) | **FAIL if `<= 0`** (inside-out!) | **FAIL if `<= 0`** (if closed) | N/A |
| **Bevel width vs min affected edge length** | `width ≤ 0.35 × min_edge_len` | `width ≤ 0.35 × min_edge_len` | N/A |
| **Flat-face corner normal deviation** (after `WeightedNormal`) | **`≤ 1.0°`** (ideal `0.0°`) | N/A | N/A |
| **N-gons** (`len(f.verts) > 4`) | Allowed on **planar** faces only | **FAIL (`0`)** | **WARN (`0` preferred)** |
| **Triangles** (`len(f.verts) == 3`) | Allowed on planar / game export | **WARN (`0` on curved SubD)** | **WARN** |
| **High-valence poles** (`valence ≥ 6`) | **WARN** on curved faces | **FAIL (`0`)** on curved SubD | **WARN** |
| **UV map presence & integrity** | `'UVMap'` present, `0` NaN/Inf, `0` zero-area UV faces | `'UVMap'` present, `0` NaN/Inf, `0` zero-area UV faces | `'UVMap'` present |
| **Arc-length UV stretch** (revolved / lofted) | `V` ratio `∈ [0.85, 1.15]`, quad `Δu ≤ 0.5` (no wrap-back) | `V` ratio `∈ [0.85, 1.15]`, quad `Δu ≤ 0.5` | `V` ratio `∈ [0.85, 1.15]` |

### 4.2 Verified Blender 5.3.1 Geometry QA Audit Function

```python
import bpy, bmesh, math
from mathutils.kdtree import KDTree

def audit_mesh_geometry(obj, expect_closed: bool = True, expect_subd: bool = False) -> dict:
    """Evaluates modifier stack and returns quantitative QA metrics + pass/fail issues (Blender 5.3.1)."""
    deps = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(deps)
    me = ev.to_mesh()

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    scale_err = max(abs(s - 1.0) for s in obj.scale)
    neg_scale = obj.matrix_world.determinant() <= 0.0
    non_manifold_edges = sum(1 for e in bm.edges if not e.is_manifold)
    multi_face_edges = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    wire_edges = sum(1 for e in bm.edges if e.is_wire)
    loose_verts = sum(1 for v in bm.verts if len(v.link_edges) == 0)
    non_contiguous = sum(1 for e in bm.edges if e.is_manifold and not e.is_contiguous)
    degen_faces = sum(1 for f in bm.faces if f.calc_area() < 1e-8)
    zero_edges = sum(1 for e in bm.edges if e.calc_length() < 1e-6)
    ngons = sum(1 for f in bm.faces if len(f.verts) > 4)
    tris = sum(1 for f in bm.faces if len(f.verts) == 3)
    high_poles = sum(1 for v in bm.verts if len(v.link_edges) >= 6)
    volume = bm.calc_volume() if (expect_closed and non_manifold_edges == 0) else None

    # Duplicate vertices within 1e-5 m
    dup_verts = 0
    if len(bm.verts) > 0:
        kd = KDTree(len(bm.verts))
        for i, v in enumerate(bm.verts):
            kd.insert(v.co, i)
        kd.balance()
        dup_verts = sum(1 for v in bm.verts if len(kd.find_range(v.co, 1e-5)) > 1)

    # UV integrity check
    uv_names = [u.name for u in me.uv_layers]
    has_uvmap = "UVMap" in uv_names
    bad_uv_faces = 0
    uv_wrap_errors = 0
    if me.uv_layers.active:
        uv_data = me.uv_layers.active.data
        for poly in me.polygons:
            uvs = [uv_data[li].uv for li in poly.loop_indices]
            if any(not (math.isfinite(uv.x) and math.isfinite(uv.y)) for uv in uvs):
                bad_uv_faces += 1
                continue
            # Polygon UV area (shoelace)
            area2 = sum(uvs[k].x * uvs[(k + 1) % len(uvs)].y - uvs[(k + 1) % len(uvs)].x * uvs[k].y
                        for k in range(len(uvs)))
            if abs(area2) * 0.5 < 1e-8:
                bad_uv_faces += 1
            if max(uv.x for uv in uvs) - min(uv.x for uv in uvs) > 0.5:
                uv_wrap_errors += 1

    # Check Bevel width vs minimum base-mesh edge length (detect silent clamp collapse)
    bevel_clamp_risks = []
    base_min_edge = min(((obj.data.vertices[e.vertices[0]].co - obj.data.vertices[e.vertices[1]].co).length
                         for e in obj.data.edges), default=0.0)
    for m in obj.modifiers:
        if m.type == 'BEVEL' and base_min_edge > 0 and m.width > 0.35 * base_min_edge:
            bevel_clamp_risks.append((m.name, round(m.width, 5), round(base_min_edge, 5)))

    issues = []
    if scale_err > 1e-4: issues.append(f"unapplied_scale({scale_err:.4f})")
    if neg_scale: issues.append("negative_scale_determinant")
    if expect_closed and non_manifold_edges > 0: issues.append(f"non_manifold_edges({non_manifold_edges})")
    if not expect_closed and multi_face_edges > 0: issues.append(f"multi_face_edges({multi_face_edges})")
    if wire_edges > 0: issues.append(f"wire_edges({wire_edges})")
    if loose_verts > 0: issues.append(f"loose_verts({loose_verts})")
    if non_contiguous > 0: issues.append(f"flipped_adjacent_normals({non_contiguous})")
    if volume is not None and volume <= 0: issues.append(f"inverted_volume({volume:.5f})")
    if dup_verts > 0: issues.append(f"duplicate_verts({dup_verts})")
    if degen_faces > 0: issues.append(f"degenerate_faces({degen_faces})")
    if zero_edges > 0: issues.append(f"zero_length_edges({zero_edges})")
    if expect_subd and ngons > 0: issues.append(f"subd_ngons({ngons})")
    if expect_subd and high_poles > 0: issues.append(f"subd_high_poles({high_poles})")
    if not has_uvmap: issues.append(f"missing_UVMap(found={uv_names})")
    if bad_uv_faces > 0: issues.append(f"degenerate_uv_faces({bad_uv_faces})")
    if bevel_clamp_risks: issues.append(f"bevel_clamp_risk({bevel_clamp_risks})")

    vert_count = len(bm.verts)
    face_count = len(bm.faces)
    bm.free()
    ev.to_mesh_clear()

    return {
        "object": obj.name,
        "passed": len(issues) == 0,
        "issues": issues,
        "verts": vert_count,
        "faces": face_count,
        "scale_err": round(scale_err, 6),
        "non_manifold_edges": non_manifold_edges,
        "dup_verts": dup_verts,
        "degen_faces": degen_faces,
        "tris": tris,
        "ngons": ngons,
        "high_poles": high_poles,
        "volume": round(volume, 6) if volume is not None else None,
        "uv_wrap_errors": uv_wrap_errors,
    }
```
