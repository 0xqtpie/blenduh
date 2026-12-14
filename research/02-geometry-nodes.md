# 02 — Geometry Nodes in Blender 5.3.1 (agent-oriented `bpy` reference)

**Scope:** procedural scattering, curve sweeps (cables, pipes, trim, molding), slats/panels/tiles, instancing and realizing, UV preservation, and smooth shading, all built from Python.
**Verification:** Unless a line says otherwise, every API detail here was run against **Blender 5.3.1** (hash `6dba84d904e6`, built 2026-12-08) with `blender --background --factory-startup --python-exit-code 1 --python <script>`. Node socket names and identifiers were dumped from live nodes. The patterns in §4 were built, evaluated through the depsgraph and checked numerically: vertex and poly counts, UV ranges, minimum point spacing, mask behaviour. A Workbench render was also checked by eye.

Legend: ✓ = verified in 5.3.1 · ? = inferred or from general knowledge, not re-tested here.

---

## 0. TL;DR — what changed and what bites agents

| # | Finding | Status |
|---|---|---|
| 1 | **`mod["Socket_2"] = value` NO LONGER WORKS.** It raises `TypeError: bpy_struct[key] = val: id properties not supported for this type`. Use **`mod.properties.inputs.<identifier>.value = value`** instead, e.g. `getattr(mod.properties.inputs, sock.identifier).value = 3.0`. | ✓ |
| 2 | Attribute-driven inputs: `mod.properties.inputs.Socket_2.type = 'ATTRIBUTE'` and `.attribute_name = "height"`. The type enum is `('VALUE','ATTRIBUTE')`. | ✓ |
| 3 | Interface: `tree.interface.new_socket(name, description="", in_out='INPUT', socket_type='DEFAULT', parent=None)`. `socket_type` must be a `NodeSocket*` idname. `"FLOAT"` is rejected. | ✓ |
| 4 | A group built through the API has `ng.is_modifier == False` (✓). It still works as a modifier (✓). Set it to `True` so the group shows up in the modifier UI (? UI not checked). | ✓/? |
| 5 | **UV maps must be `data_type='FLOAT2'`, `domain='CORNER'`** on Store Named Attribute. The enum is `CORNER`, not `FACE_CORNER`. A `FLOAT_VECTOR` corner attribute called "UVMap" is **not** treated as a UV map: `me.uv_layers` comes back empty. | ✓ |
| 6 | GN mesh primitives (Cube, Grid, …) output a **`UV Map` field, not an attribute**. Without a Store Named Attribute the mesh has **no UV layer**. | ✓ |
| 7 | Set Shade Smooth: the input/output **name is `"Mesh"` but the identifier is `"Geometry"`**. `inputs["Geometry"]` and `outputs[0]` both work. `inputs["Mesh"]` only matches by name, so prefer the identifier or an index. | ✓ |
| 8 | Several node options are now **menu sockets** (input sockets), not node properties. Merge by Distance `Mode` (`'All'`/`'Connected'`), Transform `Mode` (`'Components'`/…), Resample Curve `Mode` (`'Count'`/`'Length'`/…), Triangulate, Subdivision Surface `UV Smooth`, Fillet `Mode`, Raycast `Interpolation`. Set them with `node.inputs["Mode"].default_value = "Connected"`. Values are the **UI labels** and are case-sensitive: `"CONNECTED"` fails. | ✓ |
| 9 | Run Blender with **`--python-exit-code 1`**. Without it a Python traceback still exits with status **0**, so failures go unnoticed. | ✓ |
| 10 | Manifold boolean solver (`solver='MANIFOLD'`) on a non-manifold input (an open grid, say) returns an **empty mesh** plus a modifier warning: `('ERROR','Input 0 was not manifold')`. Read warnings with `[(w.type, w.message) for w in mod.node_warnings]`. | ✓ |
| 11 | A cyclic Curve Circle profile gives spline `Factor` 0…(n-1)/n, so the UV has a wrap seam. Fix: use an open Arc with a 2π sweep, then Merge by Distance (§4A). | ✓ |
| 12 | Collection Info sources: **exclude** the source collection (`view_layer.layer_collection.children[name].exclude = True`). That hides the originals and the GN instances still work. `collection.hide_render` does *not* hide the instances. | ✓ |

---

## 1. Node-tree interface API (5.3.1)

```python
ng = bpy.data.node_groups.new("MyGN", "GeometryNodeTree")
ng.is_modifier = True
s_in  = ng.interface.new_socket(name="Geometry", in_out="INPUT",  socket_type="NodeSocketGeometry")
s_out = ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
r = ng.interface.new_socket(name="Radius", in_out="INPUT", socket_type="NodeSocketFloat")
r.default_value = 0.03; r.min_value = 0.0; r.max_value = 10.0; r.subtype = "DISTANCE"
pnl = ng.interface.new_panel("Scatter", default_closed=False)        # new_panel(name, description="", default_closed=False)
d = ng.interface.new_socket(name="Distance Min", in_out="INPUT", socket_type="NodeSocketFloat", parent=pnl)
gi = ng.nodes.new("NodeGroupInput"); go = ng.nodes.new("NodeGroupOutput")
ng.links.new(gi.outputs["Geometry"], go.inputs["Geometry"])        # group sockets are addressable by name
```

Verified facts:
- Valid `socket_type` values: `NodeSocketFloat, NodeSocketInt, NodeSocketBool, NodeSocketVector, NodeSocketColor, NodeSocketRotation, NodeSocketMatrix, NodeSocketString, NodeSocketMenu, NodeSocketGeometry, NodeSocketObject, NodeSocketCollection, NodeSocketImage, NodeSocketMaterial, NodeSocketFont, NodeSocketSound, NodeSocketBundle, NodeSocketClosure`.
- Identifiers are assigned in creation order across inputs *and* outputs: `Socket_0`, `Socket_1`, … So the second socket you create is `Socket_1` even if it is an output. **Never hard-code `Socket_N`.** Read `.identifier` off the returned interface socket, or look it up by name (see `set_gn_input` in §4).
- Interface socket attributes: `default_value, min_value, max_value, subtype, description, hide_value, hide_in_modifier, force_non_field, structure_type ('AUTO','DYNAMIC','FIELD','GRID','LIST','SINGLE'), default_attribute_name, attribute_domain, default_input, menu_expanded, optional_label, layer_selection_field, is_panel_toggle, identifier, in_out, parent, position`.
- `subtype` accepts `DISTANCE`, `ANGLE`, `FACTOR`, `PERCENTAGE` on floats and `TRANSLATION` on vectors. The static `enum_items` lists only `DEFAULT` because the enum is built dynamically, but assignment works.
- `interface` methods: `new_socket, new_panel, remove, clear, copy, move, move_to_parent, items_tree, root_panel, active, active_index`.
- `items_tree` lists sockets in creation order. Filter with `it.item_type == 'SOCKET' and it.in_out == 'INPUT'`.
- Group Input/Output nodes carry a trailing virtual `__extend__` socket, so `len(gi.outputs)` is one larger than the input count.

## 2. Assigning the modifier and setting inputs (5.3.1)

```python
mod = obj.modifiers.new("GeometryNodes", "NODES")     # type NodesModifier
mod.node_group = ng
inp = mod.properties.inputs                            # GeometryNodesInterfaceInputs
getattr(inp, r.identifier).value = 0.05                # float (an int like 1 is accepted and stored as 1.0)
inp.Socket_6.value = 42                                # int: assigning 2.7 raises TypeError
inp.Socket_4.value = bpy.data.materials["Copper"]      # material / object / collection pointers
inp.Socket_5.value = (1, 2, 3)                         # vector
inp.Socket_2.type = 'ATTRIBUTE'; inp.Socket_2.attribute_name = "density"   # drive from a named attribute
mod.is_input_used(r.identifier); mod.is_input_visible(r.identifier)        # helpers
[(w.type, w.message) for w in mod.node_warnings]                           # evaluation warnings/errors
```

Verified behaviour:
- Each input is a struct with `.value`, `.type` (`VALUE`/`ATTRIBUTE`) and `.attribute_name`. Geometry inputs have `type='FALLBACK'` and no `value`. Material and menu inputs have no `attribute_name`.
- Assigning `.value` re-evaluates the object on the next `depsgraph.update()`. You do not need `obj.update_tag()`. Checked: z offset went 0.5 → 3.0 → 1.25.
- A new modifier starts from the interface `default_value`.
- Sockets added to the tree *after* the modifier exists show up in `mod.properties.inputs` straight away.
- `mod.properties.bl_system_properties_get()` returns a `PropertyGroup` with keys `['inputs','outputs','panels']`. That is the raw IDProperty storage, so do not write to it.
- Applying: with the object active and selected, `bpy.ops.object.modifier_apply(modifier=mod.name)` returns `{'FINISHED'}` in background mode. The applied mesh keeps `UVMap` and its materials.
- Reading the result: `ev = obj.evaluated_get(depsgraph); me = ev.to_mesh(); …; ev.to_mesh_clear()`. This works for curve objects too, because the evaluated GN output is a mesh. Unrealized instances are **not** in `to_mesh()`. Enumerate them with `for i in depsgraph.object_instances: if i.is_instance and i.parent.original == obj: i.matrix_world …`.

## 3. Verified node reference (bl_idname → sockets)

Format: `'Name'[identifier]:TYPE=default`. Identifiers are shown only where they differ from the name. *(d)* means disabled by default; it is enabled by a mode, data type or menu.

| bl_idname | Properties (enum values) | Inputs | Outputs |
|---|---|---|---|
| `GeometryNodeDistributePointsOnFaces` | `distribute_method`: `RANDOM`,`POISSON`; `use_legacy_normal`=False | Mesh, Selection=True, Distance Min=0 (POISSON), Density Max=10 (POISSON), Density=10 (RANDOM), Density Factor=1 (POISSON), Seed=0 | Points, Normal (VECTOR), Rotation (**ROTATION**) |
| `GeometryNodeInstanceOnPoints` | — | Points, Selection, Instance, Pick Instance=False, Instance Index=0, Rotation (**ROTATION**), Scale=(1,1,1) | Instances |
| `GeometryNodeRealizeInstances` | `realize_to_point_domain`=False | Geometry, Selection, Realize All=True, Depth=0, Preserve Normals=False | Geometry |
| `GeometryNodeCurveToMesh` | — | Curve, Profile Curve, **Scale**=1.0, Fill Caps=False, **Miter Scale**=False, Miter Scale Limit=2.356 | Mesh |
| `GeometryNodeSetShadeSmooth` | `domain`: `EDGE`,`FACE` (default FACE) | 'Mesh'[**Geometry**], Selection, Shade Smooth=True | 'Mesh'[**Geometry**] |
| `GeometryNodeSetMaterial` | — | Geometry, Selection, Material (MATERIAL) | Geometry |
| `GeometryNodeStoreNamedAttribute` | `data_type`: FLOAT, INT, BOOLEAN, FLOAT_VECTOR, FLOAT_COLOR, QUATERNION, FLOAT4X4, STRING, INT8, INT16_2D, INT32_2D, **FLOAT2**, FLOAT4, BYTE_COLOR; `domain`: POINT, EDGE, FACE, **CORNER**, CURVE, INSTANCE, LAYER | Geometry, Selection, Name (STRING), Value (type follows data_type; FLOAT2 → VECTOR socket) | Geometry |
| `GeometryNodeMergeByDistance` | — | Geometry, Selection, **Mode (MENU)='All'** / 'Connected', Distance=0.001 | Geometry |
| `GeometryNodeMeshBoolean` | `operation`: INTERSECT, UNION, DIFFERENCE (default); `solver`: EXACT, **FLOAT** (default), MANIFOLD | Mesh 1, Mesh 2 (**multi-input**), Self Intersection / Hole Tolerant (EXACT only) | Mesh, Intersecting Edges (EXACT only) |
| `GeometryNodeTransform` | — | Geometry, **Mode (MENU)='Components'**, Translation, Rotation (ROTATION), Scale, Transform (MATRIX) | Geometry |
| `GeometryNodeJoinGeometry` | — | Geometry (**multi-input**: link several times to `inputs[0]`) | Geometry |
| `ShaderNodeTexNoise` | `noise_dimensions`: 1D,2D,3D,4D; `noise_type`: MULTIFRACTAL, RIDGED_MULTIFRACTAL, HYBRID_MULTIFRACTAL, FBM, HETERO_TERRAIN; `normalize`=True | Vector, W (d), Scale=5, Detail=2, Roughness=0.5, Lacunarity=2, Offset (d), Gain (d), Distortion=0 | '**Factor**'[**Fac**], Color |
| `FunctionNodeRandomValue` | `data_type`: FLOAT, INT, BOOLEAN, FLOAT_VECTOR, … | FLOAT/INT/VECTOR: Min, Max, ID, Seed. BOOLEAN: Probability, ID, Seed | **Single** `Value` output whose type follows data_type (no more Value_001…) |

Other nodes used in the patterns, all verified:

- `GeometryNodeCurvePrimitiveCircle` (`mode` POINTS/RADIUS): Resolution=32, Radius=1 → Curve
- `GeometryNodeCurveArc` (`mode` RADIUS/POINTS): Resolution=16, Radius, Start Angle, Sweep Angle=5.498, Connect Center, Invert Arc → Curve
- `GeometryNodeCurvePrimitiveQuadrilateral` (`mode` RECTANGLE, PARALLELOGRAM, TRAPEZOID, KITE, POINTS): Width=2, Height=2 → Curve
- `GeometryNodeCurvePrimitiveLine` (`mode` POINTS/DIRECTION) and `GeometryNodeCurvePrimitiveBezierSegment`
- `GeometryNodeResampleCurve`: Curve, Selection, Mode (MENU 'Count'/'Length'/…), Count, Length; property `keep_last_segment`
- `GeometryNodeSplineParameter` → Factor, Length, Index
- `GeometryNodeCurveToPoints` (`mode` EVALUATED/COUNT/LENGTH) → Points, Tangent, Normal, Rotation
- `GeometryNodeSetCurveRadius` (Radius default 0.005), `GeometryNodeSetCurveTilt`, `GeometryNodeSetCurveNormal` (Mode menu), `GeometryNodeCurveSplineType`, `GeometryNodeCurveSetHandles`, `GeometryNodeFilletCurve` (Radius, Limit Radius, Mode menu 'Bézier', Count)
- `GeometryNodeCurveLength`, `GeometryNodeSampleCurve` (`mode` FACTOR/LENGTH, `use_all_curves`), `GeometryNodeMeshToCurve`, `GeometryNodePointsToCurves`
- `GeometryNodeCaptureAttribute`: property `domain`; **items** via `node.capture_items.new(socket_type, name)`, e.g. `new("FLOAT","U")`. The new input and output are addressable by **name** (`inputs["U"]`, `outputs["U"]`). Identifiers are `Value` and `Attribute`.
- `GeometryNodeInputNamedAttribute` (`data_type`) → Attribute, Exists
- `GeometryNodeInputPosition`, `GeometryNodeInputNormal` (→ Normal, **True Normal**; property `legacy_corner_normals`), `GeometryNodeInputIndex`, `GeometryNodeInputID`, `GeometryNodeInputMeshEdgeAngle` (→ Unsigned Angle, Signed Angle), `GeometryNodeInputMeshFaceArea`, `GeometryNodeInputTangent`
- `GeometryNodeProximity` (`target_element` POINTS/EDGES/FACES): '**Geometry**'[**Target**], Group ID, '**Sample Position**'[**Source Position**], Sample Group ID → Position, Distance, Is Valid
- `GeometryNodeRaycast` (`data_type`): Target Geometry, Attribute, Interpolation (MENU), Source Position, Ray Direction=(0,0,-1), Ray Length=100 → Is Hit, Hit Position, Hit Normal, Hit Distance, Attribute
- `GeometryNodeSampleNearestSurface`, `GeometryNodeSampleIndex`
- `GeometryNodeObjectInfo` (`transform_space` ORIGINAL/RELATIVE): Object, As Instance → Transform, Location, Rotation, Scale, Geometry
- `GeometryNodeCollectionInfo` (`transform_space`): Collection, Separate Children, Reset Children → Instances
- `GeometryNodeMeshGrid` (Size X/Y, Vertices X/Y=3) → Mesh, **UV Map**
- `GeometryNodeMeshCube` (Size, Vertices X/Y/Z) → Mesh, **UV Map**
- `GeometryNodeMeshLine` (`mode` OFFSET/END_POINTS, `count_mode` TOTAL/RESOLUTION): Count, Start Location, Offset=(0,0,1)
- `GeometryNodeExtrudeMesh` (`mode` VERTICES/EDGES/FACES): Mesh, Selection, Offset, Offset Scale, Individual=True → Mesh, Top, Side
- `GeometryNodeScaleElements` (`domain` FACE/EDGE): Geometry, Selection, Scale, Center, Scale Mode (MENU), Axis
- `GeometryNodeDeleteGeometry` (`mode` ALL/EDGE_FACE/ONLY_FACE, `domain`), `GeometryNodeSeparateGeometry` (→ Selection, Inverted)
- `GeometryNodeSetPosition` (Geometry, Selection, Position, Offset), `GeometryNodeSetID`, `GeometryNodeSetMeshNormal` (Mesh, Remove Custom, Edge Sharpness, Face Sharpness)
- `GeometryNodeTranslateInstances` / `RotateInstances` / `ScaleInstances` (all with Local Space=True), `GeometryNodeGeometryToInstance`, `GeometryNodeInstanceTransform`
- `GeometryNodeSubdivisionSurface` (Level, Edge Crease, Vertex Crease, Limit Surface, Quality, **UV Smooth (MENU 'Keep Boundaries')**, Boundary Smooth (MENU)), `GeometryNodeTriangulate` (Quad/N-gon Method menus), `GeometryNodeDualMesh`, `GeometryNodeUVUnwrap` (Selection, Seam, Margin, Fill Holes, Method MENU 'Angle Based', Iterations, No Flip → UV)
- `GeometryNodeBoundBox` (Geometry, Use Radius) → Bounding Box, Min, Max
- `GeometryNodeMeshToPoints` (`mode`), `GeometryNodePointsToVertices`, `GeometryNodePoints`
- `GeometryNodeSwitch` (property **`input_type`**, e.g. `'GEOMETRY'`): Switch, False, True → Output
- `GeometryNodeMenuSwitch` and `GeometryNodeIndexSwitch` (items `Item_0`…)
- `FunctionNodeCompare` (`data_type` FLOAT/INT/VECTOR/…; `operation` LESS_THAN, LESS_EQUAL, GREATER_THAN, GREATER_EQUAL, EQUAL, NOT_EQUAL, …; `mode` for vectors): A, B → Result
- `FunctionNodeBooleanMath` (`operation`): inputs [0],[1]
- `ShaderNodeMath` / `ShaderNodeVectorMath` (`operation`; duplicate input names → use index or `Value_001`), `ShaderNodeMapRange` (`data_type`, `interpolation_type`, `clamp`: Value, From/To Min/Max → **Result**), `ShaderNodeCombineXYZ`, `ShaderNodeSeparateXYZ`
- `FunctionNodeAlignRotationToVector` (`axis`, `pivot_axis`; Rotation (ROTATION), Factor, Vector → Rotation)
- `FunctionNodeAlignEulerToVector` (legacy Euler version)
- `FunctionNodeEulerToRotation`, `FunctionNodeRotateEuler`
- **Not present in 5.3.1:** `GeometryNodeSetSplineType` (use `GeometryNodeCurveSplineType`) and `GeometryNodeSmoothByAngle` (Smooth by Angle is an *asset* node group; see §5).
- Implicit conversions that link as valid: **VECTOR → ROTATION** (treated as Euler XYZ radians) and FLOAT → VECTOR (broadcast). Always assert `link.is_valid`.

---

## 4. Drop-in patterns (verified library)

The file below was executed in 5.3.1. Save it anywhere and use `sys.path.insert(0, dir); import gn_lib as G`, or paste it into a script. All four builders return a node group. Attach it with `G.add_gn_modifier(obj, ng, **{"Socket Name": value})`, which looks sockets up **by name**.

```python
# Verified on Blender 5.3.1 (factory startup, --background)
import bpy, math

# ---------- generic helpers ----------
def new_gn_tree(name, inputs=(), with_geometry_in=True):
    """inputs: list of (name, socket_type, default) e.g. ("Radius","NodeSocketFloat",0.02)"""
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.is_modifier = True                      # show in modifier "Add > Group" menus (default False when created via API)
    I = ng.interface
    if with_geometry_in:
        I.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    for nm, st, dv in inputs:
        s = I.new_socket(name=nm, in_out="INPUT", socket_type=st)
        if dv is not None and hasattr(s, "default_value"):
            s.default_value = dv
    I.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi = ng.nodes.new("NodeGroupInput");  gi.location = (-900, 0)
    go = ng.nodes.new("NodeGroupOutput"); go.location = (900, 0)
    return ng, gi, go

def node(ng, idname, loc=(0, 0), **props):
    n = ng.nodes.new(idname); n.location = loc
    for k, v in props.items():
        setattr(n, k, v)          # set enum props (data_type/domain/mode) BEFORE reading sockets
    return n

def link(ng, a, b):
    l = ng.links.new(a, b)
    assert l.is_valid, f"invalid link {a.node.name}.{a.name} -> {b.node.name}.{b.name}"
    return l

def add_gn_modifier(obj, ng, name="GeometryNodes", **values):
    """values keyed by interface socket NAME. 5.3.1: mod['Socket_2'] no longer works."""
    mod = obj.modifiers.new(name, "NODES")
    mod.node_group = ng
    for k, v in values.items():
        set_gn_input(mod, k, v)
    return mod

def set_gn_input(mod, socket_name, value):
    for it in mod.node_group.interface.items_tree:
        if it.item_type == 'SOCKET' and it.in_out == 'INPUT' and it.name == socket_name:
            getattr(mod.properties.inputs, it.identifier).value = value
            return
    raise KeyError(socket_name)

# ---------- Pattern A: cable / pipe / trim along a curve, with UVs ----------
def make_curve_sweep_tree(name="GN_CurveSweep", profile="CIRCLE", seamless=True):
    """Input geometry = curve object's curves. UVs are world-scale (meters): U = length along path,
    V = length around profile. profile: "CIRCLE" (cable/pipe) or "RECT" (trim/molding/rail).
    seamless=True (CIRCLE only): open 360-degree arc + Merge by Distance -> welded seam, V reaches the
    full circumference (a cyclic Curve Circle stops at (n-1)/n). Trade-off: no end caps."""
    ng, gi, go = new_gn_tree(name, [
        ("Radius", "NodeSocketFloat", 0.03),
        ("Profile Resolution", "NodeSocketInt", 12),
        ("Width", "NodeSocketFloat", 0.08),
        ("Height", "NodeSocketFloat", 0.04),
        ("Material", "NodeSocketMaterial", None),
    ])
    # path: capture U (length along each spline) on the path points
    sp_path = node(ng, "GeometryNodeSplineParameter", (-700, -300))
    cap_path = node(ng, "GeometryNodeCaptureAttribute", (-500, 0), domain="POINT")
    cap_path.capture_items.new("FLOAT", "U")
    link(ng, gi.outputs["Geometry"], cap_path.inputs["Geometry"])
    link(ng, sp_path.outputs["Length"], cap_path.inputs["U"])
    # profile
    if profile == "CIRCLE" and seamless:
        prof = node(ng, "GeometryNodeCurveArc", (-700, -500), mode="RADIUS")
        prof.inputs["Sweep Angle"].default_value = math.tau
        res1 = node(ng, "ShaderNodeMath", (-900, -500), operation="ADD")   # +1 point: first/last coincide
        link(ng, gi.outputs["Profile Resolution"], res1.inputs[0]); res1.inputs[1].default_value = 1
        link(ng, res1.outputs[0], prof.inputs["Resolution"])
        link(ng, gi.outputs["Radius"], prof.inputs["Radius"])
    elif profile == "CIRCLE":
        prof = node(ng, "GeometryNodeCurvePrimitiveCircle", (-700, -500), mode="RADIUS")
        link(ng, gi.outputs["Radius"], prof.inputs["Radius"])
        link(ng, gi.outputs["Profile Resolution"], prof.inputs["Resolution"])
    else:
        prof = node(ng, "GeometryNodeCurvePrimitiveQuadrilateral", (-700, -500), mode="RECTANGLE")
        link(ng, gi.outputs["Width"], prof.inputs["Width"])
        link(ng, gi.outputs["Height"], prof.inputs["Height"])
    sp_prof = node(ng, "GeometryNodeSplineParameter", (-700, -750))
    cap_prof = node(ng, "GeometryNodeCaptureAttribute", (-500, -500), domain="POINT")
    cap_prof.capture_items.new("FLOAT", "V")
    link(ng, prof.outputs["Curve"], cap_prof.inputs["Geometry"])
    link(ng, sp_prof.outputs["Length"], cap_prof.inputs["V"])
    # sweep
    c2m = node(ng, "GeometryNodeCurveToMesh", (-250, 0))
    link(ng, cap_path.outputs["Geometry"], c2m.inputs["Curve"])
    link(ng, cap_prof.outputs["Geometry"], c2m.inputs["Profile Curve"])
    c2m.inputs["Fill Caps"].default_value = True        # only has an effect with a cyclic profile
    # UV = (U, V) stored on face corners as a 2D vector named "UVMap"
    comb = node(ng, "ShaderNodeCombineXYZ", (-50, -300))
    link(ng, cap_path.outputs["U"], comb.inputs["X"])
    link(ng, cap_prof.outputs["V"], comb.inputs["Y"])
    store = node(ng, "GeometryNodeStoreNamedAttribute", (150, 0), data_type="FLOAT2", domain="CORNER")
    store.inputs["Name"].default_value = "UVMap"
    link(ng, c2m.outputs["Mesh"], store.inputs["Geometry"])
    link(ng, comb.outputs["Vector"], store.inputs["Value"])
    last = store
    if profile == "CIRCLE" and seamless:
        weld = node(ng, "GeometryNodeMergeByDistance", (250, -150))
        weld.inputs["Distance"].default_value = 1e-5     # welds verts; corner UVs stay split = clean UV seam
        link(ng, store.outputs[0], weld.inputs["Geometry"])
        last = weld
    smooth = node(ng, "GeometryNodeSetShadeSmooth", (350, 0), domain="FACE")
    link(ng, last.outputs[0], smooth.inputs["Geometry"])   # socket NAME is "Mesh", identifier "Geometry"
    smooth.inputs["Shade Smooth"].default_value = (profile == "CIRCLE")   # flat-shaded trim
    setmat = node(ng, "GeometryNodeSetMaterial", (550, 0))
    link(ng, smooth.outputs[0], setmat.inputs["Geometry"])
    link(ng, gi.outputs["Material"], setmat.inputs["Material"])
    link(ng, setmat.outputs["Geometry"], go.inputs["Geometry"])
    return ng

# ---------- Pattern B: natural ground scatter (Poisson + slope/height/proximity masks) ----------
def make_scatter_tree(name="GN_Scatter"):
    ng, gi, go = new_gn_tree(name, [
        ("Instances", "NodeSocketCollection", None),
        ("Avoid", "NodeSocketObject", None),
        ("Distance Min", "NodeSocketFloat", 0.6),
        ("Density Max", "NodeSocketFloat", 10.0),
        ("Max Slope Deg", "NodeSocketFloat", 30.0),
        ("Min Height", "NodeSocketFloat", -100.0),
        ("Max Height", "NodeSocketFloat", 100.0),
        ("Avoid Radius", "NodeSocketFloat", 1.0),
        ("Scale Min", "NodeSocketFloat", 0.6),
        ("Scale Max", "NodeSocketFloat", 1.2),
        ("Seed", "NodeSocketInt", 0),
        ("Realize", "NodeSocketBool", False),
    ])
    X = -700
    # --- masks (evaluated on the ground's FACE/corner domain via the Selection field) ---
    nrm = node(ng, "GeometryNodeInputNormal", (X, -400))
    sep_n = node(ng, "ShaderNodeSeparateXYZ", (X+200, -400))
    link(ng, nrm.outputs["Normal"], sep_n.inputs["Vector"])
    # slope: normal.z >= cos(max_slope)
    rad = node(ng, "ShaderNodeMath", (X, -550), operation="RADIANS")
    link(ng, gi.outputs["Max Slope Deg"], rad.inputs[0])
    cos = node(ng, "ShaderNodeMath", (X+200, -550), operation="COSINE")
    link(ng, rad.outputs[0], cos.inputs[0])
    slope_ok = node(ng, "FunctionNodeCompare", (X+400, -450), data_type="FLOAT", operation="GREATER_EQUAL")
    link(ng, sep_n.outputs["Z"], slope_ok.inputs["A"]); link(ng, cos.outputs[0], slope_ok.inputs["B"])
    # height band
    pos = node(ng, "GeometryNodeInputPosition", (X, -700))
    sep_p = node(ng, "ShaderNodeSeparateXYZ", (X+200, -700))
    link(ng, pos.outputs[0], sep_p.inputs[0])
    h_lo = node(ng, "FunctionNodeCompare", (X+400, -650), data_type="FLOAT", operation="GREATER_EQUAL")
    link(ng, sep_p.outputs["Z"], h_lo.inputs["A"]); link(ng, gi.outputs["Min Height"], h_lo.inputs["B"])
    h_hi = node(ng, "FunctionNodeCompare", (X+400, -800), data_type="FLOAT", operation="LESS_EQUAL")
    link(ng, sep_p.outputs["Z"], h_hi.inputs["A"]); link(ng, gi.outputs["Max Height"], h_hi.inputs["B"])
    and1 = node(ng, "FunctionNodeBooleanMath", (X+600, -500), operation="AND")
    link(ng, slope_ok.outputs[0], and1.inputs[0]); link(ng, h_lo.outputs[0], and1.inputs[1])
    and2 = node(ng, "FunctionNodeBooleanMath", (X+800, -500), operation="AND")
    link(ng, and1.outputs[0], and2.inputs[0]); link(ng, h_hi.outputs[0], and2.inputs[1])
    # --- distribute (Poisson disk: guaranteed min spacing = Distance Min) ---
    dist = node(ng, "GeometryNodeDistributePointsOnFaces", (0, 0), distribute_method="POISSON")
    link(ng, gi.outputs["Geometry"], dist.inputs["Mesh"])
    link(ng, and2.outputs[0], dist.inputs["Selection"])
    link(ng, gi.outputs["Distance Min"], dist.inputs["Distance Min"])
    link(ng, gi.outputs["Density Max"], dist.inputs["Density Max"])
    link(ng, gi.outputs["Seed"], dist.inputs["Seed"])
    # --- proximity mask (delete points near the Avoid object, e.g. a path/house) ---
    oinfo = node(ng, "GeometryNodeObjectInfo", (0, -400), transform_space="RELATIVE")
    link(ng, gi.outputs["Avoid"], oinfo.inputs["Object"])
    prox = node(ng, "GeometryNodeProximity", (200, -400), target_element="FACES")
    link(ng, oinfo.outputs["Geometry"], prox.inputs["Geometry"])          # name "Geometry", identifier "Target"
    near = node(ng, "FunctionNodeCompare", (400, -400), data_type="FLOAT", operation="LESS_THAN")
    link(ng, prox.outputs["Distance"], near.inputs["A"]); link(ng, gi.outputs["Avoid Radius"], near.inputs["B"])
    valid_and_near = node(ng, "FunctionNodeBooleanMath", (600, -400), operation="AND")
    link(ng, prox.outputs["Is Valid"], valid_and_near.inputs[0]); link(ng, near.outputs[0], valid_and_near.inputs[1])
    delete = node(ng, "GeometryNodeDeleteGeometry", (300, 0), domain="POINT")
    link(ng, dist.outputs["Points"], delete.inputs["Geometry"])
    link(ng, valid_and_near.outputs[0], delete.inputs["Selection"])
    # --- random yaw + slight tilt, aligned to ground normal; random uniform scale ---
    rnd_yaw = node(ng, "FunctionNodeRandomValue", (300, -650), data_type="FLOAT")
    rnd_yaw.inputs["Max"].default_value = math.tau
    link(ng, gi.outputs["Seed"], rnd_yaw.inputs["Seed"])
    eul = node(ng, "ShaderNodeCombineXYZ", (500, -650))
    link(ng, rnd_yaw.outputs["Value"], eul.inputs["Z"])
    align = node(ng, "FunctionNodeAlignRotationToVector", (700, -650), axis="Z")
    link(ng, eul.outputs[0], align.inputs["Rotation"])                   # vector -> rotation implicit Euler conversion
    align.inputs["Factor"].default_value = 0.35                           # partial lean toward terrain normal
    link(ng, dist.outputs["Normal"], align.inputs["Vector"])             # field: evaluated on points
    rnd_s = node(ng, "FunctionNodeRandomValue", (500, -850), data_type="FLOAT")
    link(ng, gi.outputs["Scale Min"], rnd_s.inputs["Min"]); link(ng, gi.outputs["Scale Max"], rnd_s.inputs["Max"])
    seed2 = node(ng, "ShaderNodeMath", (300, -850), operation="ADD")
    link(ng, gi.outputs["Seed"], seed2.inputs[0]); seed2.inputs[1].default_value = 17
    link(ng, seed2.outputs[0], rnd_s.inputs["Seed"])
    # --- instance a random member of a collection ---
    cinfo = node(ng, "GeometryNodeCollectionInfo", (300, 300), transform_space="ORIGINAL")
    cinfo.inputs["Separate Children"].default_value = True
    cinfo.inputs["Reset Children"].default_value = True
    link(ng, gi.outputs["Instances"], cinfo.inputs["Collection"])
    iop = node(ng, "GeometryNodeInstanceOnPoints", (600, 0))
    link(ng, delete.outputs[0], iop.inputs["Points"])
    link(ng, cinfo.outputs["Instances"], iop.inputs["Instance"])
    iop.inputs["Pick Instance"].default_value = True
    rnd_i = node(ng, "FunctionNodeRandomValue", (400, 150), data_type="INT")
    rnd_i.inputs["Max"].default_value = 1000                                 # index wraps modulo instance count
    link(ng, gi.outputs["Seed"], rnd_i.inputs["Seed"])
    link(ng, rnd_i.outputs["Value"], iop.inputs["Instance Index"])
    link(ng, align.outputs["Rotation"], iop.inputs["Rotation"])
    link(ng, rnd_s.outputs["Value"], iop.inputs["Scale"])                   # float -> vector broadcast
    # optional realize (needed for export/booleans/per-vertex edits; costs memory)
    realize = node(ng, "GeometryNodeRealizeInstances", (800, -150))
    link(ng, iop.outputs[0], realize.inputs["Geometry"])
    sw = node(ng, "GeometryNodeSwitch", (950, 0), input_type="GEOMETRY")
    link(ng, gi.outputs["Realize"], sw.inputs["Switch"])
    link(ng, iop.outputs[0], sw.inputs["False"]); link(ng, realize.outputs[0], sw.inputs["True"])
    join = node(ng, "GeometryNodeJoinGeometry", (1100, 0))
    link(ng, sw.outputs[0], join.inputs[0])
    link(ng, gi.outputs["Geometry"], join.inputs[0])                         # keep the ground itself
    go.location = (1300, 0)
    link(ng, join.outputs[0], go.inputs["Geometry"])
    return ng

# ---------- Pattern C: slats / panels / tiles ----------
def make_slats_tree(name="GN_Slats"):
    """Vertical slat wall: N boxes along X, with UVs + bevel-free hard edges. Generator (input geometry ignored)."""
    ng, gi, go = new_gn_tree(name, [
        ("Count", "NodeSocketInt", 20),
        ("Spacing", "NodeSocketFloat", 0.12),
        ("Slat Size", "NodeSocketVector", (0.06, 0.04, 2.4)),
        ("Jitter", "NodeSocketFloat", 0.005),
        ("Material", "NodeSocketMaterial", None),
    ], with_geometry_in=True)
    line = node(ng, "GeometryNodeMeshLine", (-600, 0), mode="OFFSET", count_mode="TOTAL")
    link(ng, gi.outputs["Count"], line.inputs["Count"])
    off = node(ng, "ShaderNodeCombineXYZ", (-800, -150))
    link(ng, gi.outputs["Spacing"], off.inputs["X"])
    link(ng, off.outputs[0], line.inputs["Offset"])
    cube = node(ng, "GeometryNodeMeshCube", (-600, -300))
    link(ng, gi.outputs["Slat Size"], cube.inputs["Size"])
    # store cube's generated UVs BEFORE instancing (primitives output UV as a field, not an attribute)
    st_uv = node(ng, "GeometryNodeStoreNamedAttribute", (-400, -300), data_type="FLOAT2", domain="CORNER")
    st_uv.inputs["Name"].default_value = "UVMap"
    link(ng, cube.outputs["Mesh"], st_uv.inputs["Geometry"])
    link(ng, cube.outputs["UV Map"], st_uv.inputs["Value"])
    # lift so slats sit on z=0
    sepz = node(ng, "ShaderNodeSeparateXYZ", (-800, -450))
    link(ng, gi.outputs["Slat Size"], sepz.inputs[0])
    half = node(ng, "ShaderNodeMath", (-600, -450), operation="MULTIPLY"); half.inputs[1].default_value = 0.5
    link(ng, sepz.outputs["Z"], half.inputs[0])
    lift = node(ng, "ShaderNodeCombineXYZ", (-400, -450)); link(ng, half.outputs[0], lift.inputs["Z"])
    tr = node(ng, "GeometryNodeTransform", (-200, -300))
    link(ng, st_uv.outputs[0], tr.inputs["Geometry"]); link(ng, lift.outputs[0], tr.inputs["Translation"])
    iop = node(ng, "GeometryNodeInstanceOnPoints", (0, 0))
    link(ng, line.outputs["Mesh"], iop.inputs["Points"]); link(ng, tr.outputs[0], iop.inputs["Instance"])
    # tiny random height jitter for realism
    rj = node(ng, "FunctionNodeRandomValue", (-200, 200), data_type="FLOAT_VECTOR")
    link(ng, gi.outputs["Jitter"], rj.inputs["Max"])         # float->vector broadcast (x=y=z=jitter)
    tri = node(ng, "GeometryNodeTranslateInstances", (200, 0))
    link(ng, iop.outputs[0], tri.inputs["Instances"]); link(ng, rj.outputs["Value"], tri.inputs["Translation"])
    real = node(ng, "GeometryNodeRealizeInstances", (400, 0))
    link(ng, tri.outputs[0], real.inputs["Geometry"])
    flat = node(ng, "GeometryNodeSetShadeSmooth", (550, 0)); flat.inputs["Shade Smooth"].default_value = False
    link(ng, real.outputs[0], flat.inputs["Geometry"])
    sm = node(ng, "GeometryNodeSetMaterial", (700, 0))
    link(ng, flat.outputs[0], sm.inputs["Geometry"]); link(ng, gi.outputs["Material"], sm.inputs["Material"])
    link(ng, sm.outputs[0], go.inputs["Geometry"])
    return ng

def make_tiles_tree(name="GN_Tiles"):
    """Turn any flat-ish surface into inset, extruded tiles (facade panels/floor tiles). Keeps original UVs."""
    ng, gi, go = new_gn_tree(name, [
        ("Gap", "NodeSocketFloat", 0.92),        # face scale factor (1 = no gap)
        ("Depth", "NodeSocketFloat", 0.02),
        ("Depth Jitter", "NodeSocketFloat", 0.01),
        ("Material", "NodeSocketMaterial", None),
    ])
    se = node(ng, "GeometryNodeScaleElements", (-500, 0), domain="FACE")
    link(ng, gi.outputs["Geometry"], se.inputs["Geometry"]); link(ng, gi.outputs["Gap"], se.inputs["Scale"])
    rd = node(ng, "FunctionNodeRandomValue", (-500, -300), data_type="FLOAT")
    link(ng, gi.outputs["Depth Jitter"], rd.inputs["Max"])
    add = node(ng, "ShaderNodeMath", (-300, -300), operation="ADD")
    link(ng, gi.outputs["Depth"], add.inputs[0]); link(ng, rd.outputs[0], add.inputs[1])
    ex = node(ng, "GeometryNodeExtrudeMesh", (-200, 0), mode="FACES")
    ex.inputs["Individual"].default_value = True
    link(ng, se.outputs[0], ex.inputs["Mesh"]); link(ng, add.outputs[0], ex.inputs["Offset Scale"])
    flat = node(ng, "GeometryNodeSetShadeSmooth", (0, 0)); flat.inputs["Shade Smooth"].default_value = False
    link(ng, ex.outputs["Mesh"], flat.inputs["Geometry"])
    sm = node(ng, "GeometryNodeSetMaterial", (200, 0))
    link(ng, flat.outputs[0], sm.inputs["Geometry"]); link(ng, gi.outputs["Material"], sm.inputs["Material"])
    link(ng, sm.outputs[0], go.inputs["Geometry"])
    return ng
```

### Usage, exactly as tested

```python
import bpy, math
mat = bpy.data.materials.new("Copper")

# A. Cable along a Bezier curve object (seamless world-scale UVs, smooth, material)
bpy.ops.curve.primitive_bezier_curve_add(location=(0, 0, 1)); cable = bpy.context.object
G.add_gn_modifier(cable, G.make_curve_sweep_tree(), Radius=0.05, **{"Profile Resolution": 16, "Material": mat})
# A'. Capped pipe (cyclic circle, Fill Caps works; V stops at (n-1)/n of the circumference)
G.make_curve_sweep_tree("GN_Capped", seamless=False)
# A''. Rectangular trim / baseboard / handrail along a closed curve (flat shaded)
bpy.ops.curve.primitive_bezier_circle_add(radius=2); trim = bpy.context.object
G.add_gn_modifier(trim, G.make_curve_sweep_tree("GN_Trim", profile="RECT"), Width=0.1, Height=0.05)

# B. Scatter onto a terrain mesh, avoiding a house and steep slopes
col = bpy.data.collections["ScatterSrc"]          # rocks/bushes with origin at their base, sitting at the world origin
bpy.context.view_layer.layer_collection.children[col.name].exclude = True   # hide the originals; instances still work
G.add_gn_modifier(ground, G.make_scatter_tree(), Instances=col, Avoid=house,
                  **{"Distance Min": 0.6, "Density Max": 8.0, "Max Slope Deg": 25.0, "Avoid Radius": 1.0})

# C. Slat wall (generator: ignores the host mesh) + inset/extruded facade tiles (on any grid/face)
G.add_gn_modifier(plane, G.make_slats_tree(), Count=24, Spacing=0.1, **{"Slat Size": (0.05, 0.04, 2.0)})
G.add_gn_modifier(facade_grid, G.make_tiles_tree(), Gap=0.9, Depth=0.03)
```

### Measured results (5.3.1)

| Pattern | Check | Result |
|---|---|---|
| A seamless cable (r=0.05, res 16, Bezier) | uv_layers / U / V / caps | `['UVMap']`, U 0→2.081 m (path length), V 0→0.312 (≈2πr = 0.314; polygonal), all faces smooth, material set, 32 open boundary edges (2 uncapped ends × 16), no seam boundary |
| A capped (cyclic circle) | V max / open edges | 0.293 (= 15/16 of circumference → wrap seam), 0 open edges (capped) |
| A rect trim | shading / UV | flat-shaded, `UVMap` present |
| B scatter (20×20 m grid, 60×60, hill σ≈1.6 m h=3 m) | instances / spacing | 623 instances; **min pairwise spacing = 0.600 exactly = Distance Min** |
| B slope mask | instances on hill flank (r<1.6 m) | 0 at 25°, 24 at 90° → mask works |
| B height mask | Max Height 0.2 + slope 90° | 0 on hill |
| B proximity mask | nearest instance to 2 m house cube centre | 2.059 m (≥ half-size 1 + radius 1) |
| B Avoid = None | instances | 646 (Is Valid = False → nothing deleted) |
| B Realize=True | verts / UV | 161,447 verts, `UVMap` preserved from source objects |
| B eval time | — | ~4–11 ms (instances, not realized) |
| C slats (24 × 0.1 m) | bounds / UV | x −0.022…2.329, z 0…2.005, `UVMap` present (stored from cube primitive before instancing), flat |
| C tiles (8×5 grid) | UV | source `UVMap` survives Scale Elements + Extrude |
| Terrain via Noise (`noise_dimensions='2D'`, Map Range → Set Position Offset) | z range | 0.00…1.50 = Height input |

---

## 5. Production notes per topic

### 5.1 Scattering
- **Poisson Disk** (`distribute_method='POISSON'`) guarantees that no two points are closer than `Distance Min`. Verified: measured minimum spacing equals the setting. Density is then set by `Density Max × Density Factor`. `Density Factor` can be a field (noise/mask) that thins points, and it keeps the spacing guarantee (?).
- **Collision-free instances:** Poisson only spaces *origins*. To keep instances from overlapping, set `Distance Min ≥ 2 × (max instance radius × Scale Max)`. With several scatter layers (trees, then bushes), delete layer-2 points within `r_tree + r_bush` of layer-1 points using `Proximity` (target_element='POINTS') against the layer-1 points, *before* instancing. The same Compare(Distance < R) AND Is Valid → Delete Geometry chain as the Avoid mask works here.
- **Masks are fields on the Selection input of Distribute.** They are evaluated on the source mesh: slope uses `Normal.z ≥ cos(maxSlope)` and height uses `Position.z` ranges. Use `Density Factor`, not Selection, for soft fall-off.
- **Proximity to an object:** use Object Info with `transform_space='RELATIVE'`, otherwise the avoid object's transform is ignored relative to the host. Gate with `Is Valid` so an empty Avoid slot does not delete everything.
- **Rotation:** Distribute outputs a `Rotation` (ROTATION type) that is already aligned to the face normal. For natural objects, a better default is a random yaw plus `AlignRotationToVector(axis='Z', Factor≈0.2–0.4)` toward `Normal`, so trees stay mostly vertical. Rocks can take Factor 1.0.
- **Random values:** give each Random Value node its own Seed offset (e.g. seed+17). Otherwise scale and rotation are correlated through the same hash of ID.
- **Collection variety:** Collection Info with `Separate Children=True` and `Reset Children=True`, then Instance on Points with `Pick Instance=True` and Random INT `Instance Index`. The index wraps modulo the child count.
- Model sources with the **origin at the base**, otherwise rocks sink by half their height (visible in the test render). Alternatively offset them with Translate Instances.
- **Keep instances unrealized** for viewport and render memory. They are rendered as instances in Cycles and EEVEE (?). Realize only for export, booleans, per-vertex edits or `to_mesh()` analysis. The test went from 623 instances to 161k realized vertices.
- Seeds: expose `Seed` as a modifier input so an agent can reroll a layout without rebuilding the tree.

### 5.2 Curve sweeps (cables, pipes, trim, molding)
- Path from a curve object: the GN modifier's input geometry *is* the curve. Bezier resolution comes from `curve.data.resolution_u` (default 12). For uniform segment length, put Resample Curve (`Mode='Length'`) before Curve to Mesh.
- Thickness that varies along the path: Set Curve Radius before Curve to Mesh. Curve to Mesh multiplies the profile by the point **radius** and by the `Scale` input. `bpy.ops.curve.primitive_*` curves should have radius 1.0 (?). Tilt and twist come from Set Curve Tilt.
- **Hanging cables (? recipe not executed):** generate the path in Python (catenary points into a POLY or NURBS spline), or in GN with Curve Line → Resample → Set Position with Offset Z = −sag·4·t(1−t) using Spline Parameter Factor `t`.
- **Trim and molding:** RECT or a custom profile from a second curve object (Object Info → Geometry into Profile Curve). Use flat shading or Smooth by Angle. `Miter Scale=True` keeps the profile width constant at sharp corners (new socket; ? not visually tested).
- **UV recipe (verified):** Capture `Spline Parameter.Length` on the **path** (POINT domain) as U, and on the **profile** as V. Both captured values survive Curve to Mesh. Combine XYZ(U, V) → Store Named Attribute (FLOAT2, CORNER, "UVMap"). Using `Length` rather than `Factor` gives world-scale UVs, so one texture tiles at consistent texel density on cables of different lengths. Use `Factor` if you want 0–1 stretch.
- Seam: covered in §0 #11 and in pattern A's `seamless` flag. Merge by Distance welds the vertices while the per-corner UVs stay split, which gives a correct seam with smooth shading across it.

### 5.3 Slats, panels, tiles, facades
- **Repetition along an axis:** Mesh Line (Count, Offset) → Instance on Points(Cube) → Realize. Sit the slats on z=0 by translating the cube by +½ height.
- **Per-face detail on any surface:** Scale Elements (FACE, Scale<1 = grout gap) → Extrude Mesh (Individual=True, Offset Scale = depth + random). This keeps the host's UVs. Selecting by `Index % 2` or a Random BOOLEAN gives checker or missing-tile variation.
- **Window grids on a facade (? recipe not executed):** a Grid primitive (store its UV!) → Delete Geometry with selection by Position ranges → Extrude inward → Set Material on `Top` with a second Set Material. Or use Mesh Boolean (multi-input `Mesh 2`) with `solver='EXACT'`, which tolerates open meshes, or `'MANIFOLD'`, which is fastest but needs closed inputs.
- Use flat shading for architectural pieces (`Shade Smooth=False`). Bevels can come afterwards from a Bevel modifier (?), but a modifier after GN works on the realized mesh only.

### 5.4 Instancing and realizing
- Realize Instances keeps every attribute, including `UVMap`, `material_index` and materials (verified for collection objects and for GN primitives that had UVs stored).
- 5.3.1 Realize has `Realize All`, `Depth` and `Selection` inputs for partial or nested realization, plus the `realize_to_point_domain` property.
- Materials: Set Material inside GN assigns the material to the evaluated mesh's slot list. Instanced objects keep their own materials.

### 5.5 Smooth shading
- `Set Shade Smooth` with `domain='FACE'` writes `sharp_face`. With `domain='EDGE'` and `Shade Smooth=False` it writes `sharp_edge=True` for the selection.
- **Smooth by Angle inside GN (verified):** SetShadeSmooth(FACE, True) → SetShadeSmooth(EDGE, False, Selection = EdgeAngle.Unsigned > angle). On a 32-sided cylinder at 30° this marked 64/96 sharp edges: the two cap rings.
- Built-in operators work in background mode: `bpy.ops.object.shade_auto_smooth(angle=…)` adds the **"Smooth by Angle" NODES modifier** (an Essentials asset node group), and `bpy.ops.object.shade_smooth_by_angle(angle=…)` sets the mesh data directly. Auto Smooth on mesh data was removed in 4.1.

---

## 6. Pitfalls checklist (for agents)

1. Do not write `mod["Socket_N"]` or hard-code `Socket_N`. Resolve by name, as `set_gn_input()` does.
2. Set enum properties (`data_type`, `domain`, `mode`, `distribute_method`, `solver`) **before** linking or reading sockets. The socket set and types change; Random Value's `Value` output type follows `data_type`.
3. Socket names are not unique on Math nodes (`Value`, `Value_001`). Use indices. Names and identifiers also differ on SetShadeSmooth (`Geometry`), Proximity (`Target`, `Source Position`) and Noise (`Fac`).
4. Menu-socket values are UI labels (`"Connected"`, `"Length"`), not upper-case enum ids.
5. A UV attribute must be FLOAT2 on the CORNER domain and named `UVMap`, or match the name the material's UV Map node expects. Primitives need an explicit Store.
6. A GN generator ignores the host mesh unless the group joins it back in (scatter pattern: Join(instances, ground)).
7. `to_mesh()` omits unrealized instances. Count them via `depsgraph.object_instances`.
8. The Manifold boolean on open geometry returns empty. Check `mod.node_warnings`.
9. Source collections for scattering: exclude them from the view layer rather than using `hide_render`.
10. Always use `--python-exit-code 1` in headless runs, and `assert link.is_valid` after `links.new`.
11. Poisson `Density` (RANDOM-mode socket) is disabled in POISSON mode. Drive `Density Max` and `Density Factor` instead.
12. `ng.is_modifier` is False for API-built groups (✓). Setting it True should make the group appear in the Add Modifier → Geometry Nodes UI list (? UI not checked). The API works without it (✓).

## 7. Reproduction
The scripts used for verification are `introspect.py` (node socket dump), `mod*.py` (modifier API), `gn_lib.py` (the library above), `test_patterns.py` and `test2–6.py` (evaluation checks). They were run from a session scratch directory with:
`/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup --python-exit-code 1 --python <script>`.
