"""Live Blender 5.3.1 verification for blenduh.ingest (real-world asset ingestion).

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_ingest.py -- [out_dir]

Builds a beveled hero with a parented knob, a Principled material and a UV map, exports it
with Blender's own exporters to .glb, .gltf, .obj, .stl, .ply, .usd, .usda, .usdc, .usdz, .fbx and
.blend (with and without a HERO collection), wipes the scene and re-imports every file via
``ingest.import_asset``. Asserts exact target_size scaling, floor grounding, XY centring,
exclusive HERO placement, hierarchy / material / UV preservation where the format carries
them, apply_scale, inspect_asset output and error handling. DeprecationWarning is an error
and any other warning raised during the run fails it.
"""

import os
import sys
import tempfile
import time
import warnings

warnings.simplefilter("error", DeprecationWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "skills", "blender-production", "tools")
sys.path.insert(0, TOOLS)

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_ingest_")
os.makedirs(OUT, exist_ok=True)

import bpy  # noqa: E402
import numpy as np  # noqa: E402,F401  (import before recording: numpy's macOS subnormal probe)

import blenduh as B  # noqa: E402
from blenduh import _compat as C  # noqa: E402
from blenduh import ingest  # noqa: E402

RESULTS = []
T0 = time.time()


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail}]" if detail != "" else ""), flush=True)
    if not cond:
        raise AssertionError(f"{name} {detail}")


def raises(exc, fn, *a, **k):
    try:
        fn(*a, **k)
    except exc as e:
        return str(e) or exc.__name__
    return None


# ---------------------------------------------------------------------------
# Source asset
# ---------------------------------------------------------------------------

def build_source():
    B.new_scene()
    body = B.rounded_box("Body", size=(0.24, 0.12, 0.06), corner_radius=0.015, edge_bevel=0.004)
    knob = B.chamfered_cylinder("Knob", radius=0.02, depth=0.03, bevel_width=0.003)
    knob.location = (0.06, 0.0, 0.06)  # sits exactly on the body's top face
    knob.parent = body
    mat = bpy.data.materials.new("Brass")
    bsdf = C.get_bsdf(mat)
    C.set_bsdf_input(bsdf, "Base Color", (0.8, 0.6, 0.25, 1.0))
    C.set_bsdf_input(bsdf, "Metallic", 1.0)
    C.set_bsdf_input(bsdf, "Roughness", 0.3)
    body.data.materials.append(mat)
    knob.data.materials.append(mat)
    body.location = (1.5, -0.7, 0.25)  # off-origin, floating: import must re-centre and ground
    bpy.context.view_layer.update()
    return body, knob


def export_all(body, knob):
    paths = {}

    def p(name):
        return os.path.join(OUT, name)

    bpy.ops.export_scene.gltf(filepath=p("asset.glb"), export_format="GLB")
    bpy.ops.export_scene.gltf(filepath=p("asset.gltf"), export_format="GLTF_SEPARATE")
    bpy.ops.wm.obj_export(filepath=p("asset.obj"))
    bpy.ops.wm.stl_export(filepath=p("asset.stl"))
    bpy.ops.wm.ply_export(filepath=p("asset.ply"))
    bpy.ops.wm.usd_export(filepath=p("asset.usd"))
    bpy.ops.wm.usd_export(filepath=p("asset.usda"))
    bpy.ops.wm.usd_export(filepath=p("asset.usdc"))
    bpy.ops.wm.usd_export(filepath=p("asset.usdz"))
    bpy.ops.export_scene.fbx(filepath=p("asset.fbx"))
    bpy.ops.wm.save_as_mainfile(filepath=p("asset.blend"), copy=True)
    # a .blend without a HERO collection: objects in PROPS, plus a camera that must be skipped
    props = C.ensure_collection("PROPS")
    for o in (body, knob):
        C.link_to_collection(o, "PROPS", exclusive=True)
    hero = bpy.data.collections.get("HERO")
    if hero is not None:
        bpy.data.collections.remove(hero)
    cam = bpy.data.objects.new("StrayCam", bpy.data.cameras.new("StrayCam"))
    props.objects.link(cam)
    bpy.ops.wm.save_as_mainfile(filepath=p("asset_nohero.blend"), copy=True)
    for ext in ("glb", "gltf", "obj", "stl", "ply", "usd", "usda", "usdc", "usdz", "fbx", "blend"):
        paths[ext] = p(f"asset.{ext}")
    paths["blend_nohero"] = p("asset_nohero.blend")
    for k, v in paths.items():
        check(f"export {k} written", os.path.isfile(v) and os.path.getsize(v) > 0, os.path.basename(v))
    return paths


# format -> (has material, has uv, keeps hierarchy)
CAPS = {
    "glb": (True, True, True), "gltf": (True, True, True), "obj": (True, True, False),
    "stl": (False, False, False), "ply": (False, True, False), "usd": (True, True, True),
    "usda": (True, True, True), "usdc": (True, True, True), "usdz": (True, True, True), "fbx": (True, True, True),
    "blend": (True, True, True), "blend_nohero": (True, True, True),
}


def verify_import(key, path, target=0.5):
    B.new_scene()
    res = ingest.import_asset(path, name="Gadget", target_size=target)
    has_mat, has_uv, keeps_tree = CAPS[key]
    size, (bmin, bmax) = res["size"], res["bounds"]
    check(f"{key}: target_size exact", abs(max(size) - target) < 1e-3, f"max={max(size):.6f}")
    check(f"{key}: grounded min_z == 0", abs(bmin[2]) < 1e-4, f"min_z={bmin[2]:.2e}")
    cx, cy = (bmin[0] + bmax[0]) / 2, (bmin[1] + bmax[1]) / 2
    check(f"{key}: centred on XY", abs(cx) < 1e-4 and abs(cy) < 1e-4, f"({cx:.1e}, {cy:.1e})")
    # independent re-measure of the evaluated scene
    lo, hi = C.evaluated_world_bounds(res["meshes"])
    check(f"{key}: bounds match scene", (lo - type(lo)(bmin)).length < 1e-6 and (hi - type(hi)(bmax)).length < 1e-6)
    hero = bpy.data.collections["HERO"]
    exclusive = all(tuple(o.users_collection) == (hero,) for o in res["objects"])
    check(f"{key}: every object only in HERO", exclusive and len(res["objects"]) >= 1,
          [o.name for o in res["objects"]])
    check(f"{key}: format reported", res["format"] == os.path.splitext(path)[1].lower(), res["format"])
    root = res["root"]
    check(f"{key}: single root named Gadget", hasattr(root, "name") and root.name == "Gadget",
          getattr(root, "name", root))
    check(f"{key}: root has no parent", root.parent is None)
    check(f"{key}: triangles > 0", res["triangles"] > 100, res["triangles"])
    check(f"{key}: helper empties pruned", not any(o.type == "EMPTY" and not o.children for o in res["objects"]),
          res["pruned"])
    if has_mat:
        check(f"{key}: material preserved", "Brass" in res["materials"], res["materials"])
    if has_uv:
        check(f"{key}: UV map preserved", len(res["uv_layers"]) >= 1, res["uv_layers"])
    if keeps_tree:
        parented = [m for m in res["meshes"] if m.parent is not None and m.parent in res["objects"]]
        check(f"{key}: hierarchy preserved (no wrapper needed)", not res["wrapped"] and len(parented) >= 1,
              [(m.name, m.parent.name) for m in parented])
    else:
        check(f"{key}: split roots wrapped in Gadget empty", res["wrapped"] == (len(res["meshes"]) > 1))
    if key == "blend_nohero":
        check(f"{key}: stray camera skipped", not any(o.type == "CAMERA" for o in res["objects"]))
    check(f"{key}: audit ran", isinstance(res["audit"], dict) and "ok" in res["audit"],
          [f["code"] for f in res["audit"]["fails"]])
    insp = ingest.inspect_asset()
    check(f"{key}: inspect_asset counts", insp["object_count"] == len(res["objects"])
          and insp["mesh_count"] == len(res["meshes"]), (insp["object_count"], insp["mesh_count"]))
    check(f"{key}: inspect_asset size", abs(max(insp["size"]) - target) < 1e-3 and abs(insp["min_z"]) < 1e-4,
          insp["size"])
    check(f"{key}: inspect_asset triangles", insp["triangles"] == res["triangles"], insp["triangles"])
    if has_mat:
        brass = next((m for m in insp["materials"] if m["name"] == "Brass"), None)
        check(f"{key}: inspect material summary", brass is not None and brass["principled"]
              and abs(brass["metallic"] - 1.0) < 1e-3 and abs(brass["roughness"] - 0.3) < 1e-3, brass)
    check(f"{key}: inspect audit summary", isinstance(insp["audit"], dict) and "fails" in insp["audit"])
    return res


def main():
    print(f"blenduh ingest live test - Blender {bpy.app.version_string} - out: {OUT}")
    body, knob = build_source()
    src_lo, src_hi = C.evaluated_world_bounds([body, knob])
    src_size = src_hi - src_lo
    check("source asset built", abs(src_size.z - 0.09) < 1e-4, tuple(round(v, 4) for v in src_size))
    paths = export_all(body, knob)

    for key in CAPS:
        verify_import(key, paths[key])

    # multi-root asset (OBJ splits the hierarchy) wraps into a parent empty
    B.new_scene()
    res = ingest.import_asset(paths["obj"], name="Kit", target_size=1.0)
    root = res["root"]
    check("obj: multi-root wrapped in empty", root.type == "EMPTY" and len(root.children) == 2,
          [c.name for c in root.children])
    check("obj: wrapper empty sits at origin", root.matrix_world.translation.length < 1e-6,
          tuple(root.matrix_world.translation))
    check("obj: wrapper carries uniform scale", abs(root.scale.x - res["scale_factor"]) < 1e-5
          and abs(root.scale.x - root.scale.z) < 1e-6, tuple(root.scale))

    # no normalisation: asset keeps its exported world placement
    B.new_scene()
    res = ingest.import_asset(paths["glb"], ground=False, center_xy=False, audit=False)
    lo, hi = res["bounds"]
    check("glb: ground/center off keeps placement",
          max(abs(a - b) for a, b in zip(lo, src_lo, strict=True)) < 1e-4 and max(abs(a - b) for a, b in zip(hi, src_hi, strict=True)) < 1e-4,
          (tuple(round(v, 4) for v in lo), tuple(round(v, 4) for v in src_lo)))
    check("glb: audit=False -> None", res["audit"] is None)
    check("glb: unnamed root keeps its name", res["root"].name == "Body", res["root"].name)

    # ground only: XY untouched, floor exact
    B.new_scene()
    res = ingest.import_asset(paths["fbx"], ground=True, center_xy=False, audit=False)
    lo, hi = res["bounds"]
    check("fbx: ground-only keeps XY", abs(lo[0] - src_lo.x) < 1e-4 and abs(lo[1] - src_lo.y) < 1e-4)
    check("fbx: ground-only floor exact", abs(lo[2]) < 1e-4, lo[2])

    # apply_scale on a hierarchy (parents first): every scale back to 1, size unchanged
    for key in ("glb", "obj"):
        B.new_scene()
        res = ingest.import_asset(paths[key], name="Scaled", target_size=2.0, apply_scale=True)
        scales = [tuple(o.scale) for o in res["objects"]]
        check(f"{key}: apply_scale baked", res["scale_applied"] and all(
            max(abs(s - 1.0) for s in sc) < 1e-5 for sc in scales), scales)
        lo, hi = C.evaluated_world_bounds(res["meshes"])
        check(f"{key}: apply_scale keeps size", abs(max(hi - lo) - 2.0) < 1e-3 and abs(lo.z) < 1e-4,
              tuple(round(v, 5) for v in hi - lo))
        codes = [f["code"] for f in res["audit"]["fails"] + res["audit"]["warns"]]
        check(f"{key}: audit has no unapplied scale", "GEO_UNAPPLIED_SCALE" not in codes, codes)

    # custom collection + inspect by object / list / collection
    B.new_scene()
    res = ingest.import_asset(paths["usd"], collection="PROPS_IN", target_size=0.3, name="Usd")
    check("custom collection used", all(tuple(o.users_collection) == (bpy.data.collections["PROPS_IN"],)
                                        for o in res["objects"]))
    by_obj = ingest.inspect_asset(res["root"])
    by_coll = ingest.inspect_asset("PROPS_IN")
    by_list = ingest.inspect_asset(res["meshes"])
    by_res = ingest.inspect_asset(res)
    check("inspect by object == by collection", by_obj["triangles"] == by_coll["triangles"] == res["triangles"])
    check("inspect by list / result", by_list["mesh_count"] == by_res["mesh_count"] == len(res["meshes"]))
    check("inspect HERO empty when unused", ingest.inspect_asset("HERO")["mesh_count"] == 0
          if "HERO" in bpy.data.collections else True)
    check("inspect unknown name raises", raises(KeyError, ingest.inspect_asset, "NoSuchThing") is not None)

    # errors
    n_before = len(bpy.data.objects)
    check("missing file -> FileNotFoundError",
          raises(FileNotFoundError, ingest.import_asset, os.path.join(OUT, "nope.glb")) is not None)
    bad = os.path.join(OUT, "asset.xyz")
    with open(bad, "w") as fh:
        fh.write("not an asset")
    msg = raises(ValueError, ingest.import_asset, bad)
    check("unsupported extension -> ValueError", msg is not None and ".xyz" in msg, msg)
    check("no extension -> ValueError", raises(ValueError, ingest.import_asset, os.path.join(OUT, "asset")) is not None)
    check("target_size <= 0 -> ValueError",
          raises(ValueError, ingest.import_asset, paths["glb"], target_size=0) is not None)
    check("failed calls import nothing", len(bpy.data.objects) == n_before)
    check("SUPPORTED_FORMATS complete", set(ingest.SUPPORTED_FORMATS) == {
        ".glb", ".gltf", ".obj", ".stl", ".ply", ".usd", ".usda", ".usdc", ".usdz", ".fbx", ".blend"})
    check("verbs exported", set(ingest.__all__) >= {"import_asset", "inspect_asset"})


with warnings.catch_warnings(record=True) as CAUGHT:
    warnings.simplefilter("always")
    warnings.filterwarnings("error", category=DeprecationWarning)
    main()
check("0 warnings raised during run", len(CAUGHT) == 0, [str(w.message)[:120] for w in CAUGHT])
print(f"\nblenduh ingest: {sum(ok for _, ok in RESULTS)}/{len(RESULTS)} checks passed, 0 warnings "
      f"in {time.time() - T0:.1f}s")
