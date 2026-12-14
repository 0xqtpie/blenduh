"""blenduh.ingest — real-world asset ingestion: import, normalise, audit, inspect.

``import_asset(path)`` brings a downloaded / client-supplied asset into the scene through
Blender 5.3.1's native importers (every operator below is probed and live-verified, zero
deprecation warnings), then normalises it the blenduh way:

    .glb / .gltf                  bpy.ops.import_scene.gltf(merge_vertices=True)
    .obj                          bpy.ops.wm.obj_import
    .stl                          bpy.ops.wm.stl_import
    .ply                          bpy.ops.wm.ply_import(merge_verts=True)
    .usd / .usda / .usdc / .usdz  bpy.ops.wm.usd_import
    .fbx                          bpy.ops.import_scene.fbx
    .blend                        bpy.data.libraries.load (append: HERO collection if present,
                                  else every geometry / empty / armature object)

Everything new lands exclusively in ``collection`` (default ``HERO``), parent/child
hierarchies are preserved and transformed only at their top-level roots, the evaluated
world AABB is uniformly scaled to ``target_size`` (largest axis), centred on XY and
grounded at ``min_z == 0``. Childless helper empties (e.g. USD's ``_materials`` scope)
are pruned. ``inspect_asset()`` summarises any object / list / collection.
"""

from __future__ import annotations

import os

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import _compat as C
from . import geometry as G

__all__ = ["import_asset", "inspect_asset", "SUPPORTED_FORMATS"]

SUPPORTED_FORMATS = (".glb", ".gltf", ".obj", ".stl", ".ply", ".usd", ".usda", ".usdc", ".usdz",
                     ".fbx", ".blend")
_MESHABLE = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
_BLEND_KEEP = {"MESH", "CURVE", "SURFACE", "FONT", "META", "EMPTY", "ARMATURE", "CURVES",
               "POINTCLOUD", "VOLUME", "GREASEPENCIL", "LATTICE"}


# ---------------------------------------------------------------------------
# Importers
# ---------------------------------------------------------------------------

def _run_importer(path: str, ext: str) -> None:
    if ext in (".glb", ".gltf"):
        # glTF splits vertices at every UV/normal seam: weld them so closed meshes audit manifold
        res = bpy.ops.import_scene.gltf(filepath=path, merge_vertices=True)
    elif ext == ".obj":
        res = bpy.ops.wm.obj_import(filepath=path)
    elif ext == ".stl":
        res = bpy.ops.wm.stl_import(filepath=path)
    elif ext == ".ply":
        res = bpy.ops.wm.ply_import(filepath=path, merge_verts=True)
    elif ext in (".usd", ".usda", ".usdc", ".usdz"):
        res = bpy.ops.wm.usd_import(filepath=path)
    elif ext == ".fbx":
        res = bpy.ops.import_scene.fbx(filepath=path)
    else:  # pragma: no cover - guarded by import_asset
        raise ValueError(ext)
    if "FINISHED" not in res:
        raise RuntimeError(f"import_asset: Blender importer for {ext} returned {sorted(res)} on {path}")


def _append_blend(path: str) -> None:
    """Append the HERO collection's objects (or every kept-type object) from ``path``."""
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        hero = next((n for n in src.collections if n.upper() == "HERO"), None)
        if hero is not None:
            dst.collections = [hero]
        else:
            dst.objects = list(src.objects)
    if hero is not None:
        colls = [c for c in dst.collections if c is not None]
        objs = {o for c in colls for o in c.all_objects}
        for o in objs:  # pull in parents outside HERO so the hierarchy stays intact
            p = o.parent
            while p is not None:
                objs.add(p)
                p = p.parent
        holder = C.ensure_collection("__blenduh_ingest_tmp")
        for o in objs:
            if o.name not in holder.objects:
                holder.objects.link(o)
        for c in colls:
            for sub in reversed([c, *c.children_recursive]):
                bpy.data.collections.remove(sub)
        return
    for o in dst.objects:
        if o is None:
            continue
        if o.type in _BLEND_KEEP:
            bpy.context.scene.collection.objects.link(o)
        else:
            bpy.data.objects.remove(o, do_unlink=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _triangles(objs, dg=None) -> int:
    dg = dg or bpy.context.evaluated_depsgraph_get()
    total = 0
    for o in objs:
        if o.type not in _MESHABLE:
            continue
        ob = o.evaluated_get(dg)
        try:
            me = ob.to_mesh()
        except RuntimeError:
            continue
        if me is not None and len(me.polygons):
            lt = np.empty(len(me.polygons), dtype=np.int64)
            me.polygons.foreach_get("loop_total", lt)
            total += int(np.maximum(lt - 2, 0).sum())
        ob.to_mesh_clear()
    return total


def _materials(objs) -> list:
    seen = []
    for o in objs:
        for slot in getattr(o, "material_slots", ()):
            if slot.material is not None and slot.material not in seen:
                seen.append(slot.material)
    return seen


def _uv_layers(objs) -> list:
    names = []
    for o in objs:
        if o.type == "MESH":
            for uv in o.data.uv_layers:
                if uv.name not in names:
                    names.append(uv.name)
    return names


def _material_summary(mat) -> dict:
    """Read-only Principled BSDF summary (never creates nodes)."""
    out = {"name": mat.name, "principled": False}
    tree = mat.node_tree
    bsdf = None
    if tree is not None:
        bsdf = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is None:
        out["base_color"] = [round(float(c), 4) for c in mat.diffuse_color]
        return out
    out["principled"] = True
    for key, sock in (("base_color", "Base Color"), ("metallic", "Metallic"),
                      ("roughness", "Roughness"), ("transmission", "Transmission Weight")):
        s = bsdf.inputs.get(sock)
        if s is None:
            continue
        if s.is_linked:
            out[key] = "texture"
        elif key == "base_color":
            out[key] = [round(float(c), 4) for c in s.default_value]
        else:
            out[key] = round(float(s.default_value), 4)
    out["textures"] = sorted({n.image.name for n in tree.nodes
                              if n.bl_idname == "ShaderNodeTexImage" and n.image is not None})
    return out


def _audit_summary(verdict: dict) -> dict:
    return {"ok": bool(verdict.get("ok")),
            "fails": [f"{f['code']}:{f['object']}" for f in verdict.get("fails", [])],
            "warns": [w["code"] + ":" + str(w.get("object")) for w in verdict.get("warns", [])]}


def _top_down(objs) -> list:
    depth = {}
    for o in objs:
        d, p = 0, o.parent
        while p is not None:
            d, p = d + 1, p.parent
        depth[o] = d
    return sorted(objs, key=lambda o: (depth[o], o.name))


def _apply_scale_safely(objs) -> tuple[bool, str | None]:
    """Bake object scale into data, parents first; refuse when it could break the asset."""
    for o in objs:
        if o.type == "ARMATURE" or any(m.type == "ARMATURE" for m in getattr(o, "modifiers", ())):
            return False, f"{o.name}: armature / skinned mesh (scale would break the rig)"
        if o.type in _MESHABLE and o.data is not None and o.data.users > 1:
            return False, f"{o.name}: mesh data shared by {o.data.users} users"
        if o.type not in _MESHABLE and o.type != "EMPTY":
            return False, f"{o.name}: {o.type} object"
    for o in _top_down(objs):
        C.apply_scale(o)
    return True, None


# ---------------------------------------------------------------------------
# Public verbs
# ---------------------------------------------------------------------------

def import_asset(path, *, name: str | None = None, target_size: float | None = None,
                 ground: bool = True, center_xy: bool = True, collection: str = "HERO",
                 apply_scale: bool = False, audit: bool = True) -> dict:
    """Import a real-world asset (glb/gltf/obj/stl/ply/usd*/fbx/blend), normalised into ``collection``.

    Hierarchies are kept; only top-level roots move. ``name`` renames a single root or wraps
    several roots in a new parent empty. ``target_size`` uniformly scales so the largest
    evaluated world dimension equals it; ``center_xy`` / ``ground`` put the AABB XY centre at
    the origin and ``min_z`` at 0. ``apply_scale`` bakes scale into mesh data when safe.
    Returns ``{path, format, root, objects, meshes, size, bounds, triangles, materials,
    uv_layers, audit, collection, scale_factor, scale_applied, pruned, wrapped}``.
    """
    path = os.path.abspath(os.path.expanduser(os.fspath(path)))
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED_FORMATS:
        raise ValueError(f"import_asset: unsupported format {ext or '(none)'!r} for {path}; "
                         f"supported: {', '.join(SUPPORTED_FORMATS)}")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"import_asset: no such file {path}")
    if target_size is not None and not float(target_size) > 0.0:
        raise ValueError(f"import_asset: target_size must be > 0, got {target_size!r}")

    before = set(bpy.data.objects)
    if ext == ".blend":
        _append_blend(path)
    else:
        _run_importer(path, ext)
    imported = [o for o in bpy.data.objects if o not in before]

    # prune childless helper empties (USD "_materials" scope, stray locators)
    pruned = []
    changed = True
    while changed:
        changed = False
        for o in list(imported):
            if o.type == "EMPTY" and o.instance_collection is None and not o.children:
                pruned.append(o.name)
                imported.remove(o)
                bpy.data.objects.remove(o, do_unlink=True)
                changed = True
    tmp = bpy.data.collections.get("__blenduh_ingest_tmp")
    if not imported:
        if tmp is not None:
            bpy.data.collections.remove(tmp)
        raise ValueError(f"import_asset: {path} produced no objects")

    coll = C.ensure_collection(collection)
    for o in imported:
        C.link_to_collection(o, coll.name, exclusive=True)
    if tmp is not None:
        bpy.data.collections.remove(tmp)

    imported_set = set(imported)
    meshes = sorted((o for o in imported if o.type in _MESHABLE), key=lambda o: o.name)
    if not meshes:
        raise ValueError(f"import_asset: {path} contains no mesh geometry "
                         f"(got {sorted({o.type for o in imported})})")
    view_layer = bpy.context.view_layer
    view_layer.update()
    bmin, bmax = C.evaluated_world_bounds(meshes)
    roots = sorted((o for o in imported if o.parent not in imported_set), key=lambda o: o.name)

    wrapped = False
    if name:
        if len(roots) == 1:
            roots[0].name = str(name)
        else:
            pivot = Vector(((bmin.x + bmax.x) / 2.0, (bmin.y + bmax.y) / 2.0, bmin.z))
            holder = bpy.data.objects.new(str(name), None)
            holder.empty_display_type = "PLAIN_AXES"
            holder.empty_display_size = max(0.05, float(max(bmax - bmin)) * 0.25)
            coll.objects.link(holder)
            holder.location = pivot
            view_layer.update()
            inv = holder.matrix_world.inverted()
            for r in roots:
                mw = r.matrix_world.copy()
                r.parent = holder
                r.matrix_parent_inverse = inv
                r.matrix_world = mw
            imported.append(holder)
            roots, wrapped = [holder], True
        view_layer.update()

    # one world-space transform for every root: scale about the AABB bottom-centre, then shift
    pivot = Vector(((bmin.x + bmax.x) / 2.0, (bmin.y + bmax.y) / 2.0, bmin.z))
    size = bmax - bmin
    s = 1.0
    if target_size is not None:
        biggest = float(max(size))
        if biggest <= 1e-12:
            raise ValueError(f"import_asset: {path} has zero extent; cannot scale to {target_size}")
        s = float(target_size) / biggest
    dest = pivot.copy()
    if center_xy:
        dest.x = dest.y = 0.0
    if ground:
        dest.z = 0.0
    xform = Matrix.Translation(dest) @ Matrix.Scale(s, 4) @ Matrix.Translation(-pivot)
    if s != 1.0 or (dest - pivot).length > 0.0:
        for r in roots:
            r.matrix_world = xform @ r.matrix_world
        view_layer.update()

    scale_applied, scale_note = False, None
    if apply_scale:
        scale_applied, scale_note = _apply_scale_safely(imported)
        view_layer.update()

    bmin, bmax = C.evaluated_world_bounds(meshes)
    if ground:  # absorb float drift so the floor contact is exact
        dz = -bmin.z
        if abs(dz) > 0.0:
            for r in roots:
                r.matrix_world = Matrix.Translation((0.0, 0.0, dz)) @ r.matrix_world
            view_layer.update()
            bmin, bmax = C.evaluated_world_bounds(meshes)
    size = bmax - bmin
    mats = _materials(meshes)
    result = {
        "path": path, "format": ext, "collection": coll.name,
        "root": roots[0] if len(roots) == 1 else roots,
        "objects": imported, "meshes": meshes,
        "size": tuple(float(v) for v in size),
        "bounds": (tuple(float(v) for v in bmin), tuple(float(v) for v in bmax)),
        "triangles": _triangles(meshes),
        "materials": [m.name for m in mats],
        "uv_layers": _uv_layers(meshes),
        "scale_factor": s, "scale_applied": scale_applied, "pruned": pruned, "wrapped": wrapped,
        "audit": G.audit_geometry(meshes) if audit else None,
    }
    if scale_note:
        result["scale_skipped"] = scale_note
    return result


def _resolve(target) -> list:
    if target is None:
        target = "HERO"
    if isinstance(target, str):
        coll = bpy.data.collections.get(target)
        if coll is not None:
            return list(coll.all_objects)
        obj = bpy.data.objects.get(target)
        if obj is None:
            raise KeyError(f"inspect_asset: no collection or object named {target!r}")
        target = obj
    if isinstance(target, bpy.types.Collection):
        return list(target.all_objects)
    if isinstance(target, bpy.types.Object):
        return [target, *target.children_recursive]
    if isinstance(target, dict) and "objects" in target:  # an import_asset() result
        return list(target["objects"])
    out = []
    for t in target:
        for o in _resolve(t):
            if o not in out:
                out.append(o)
    return out


def inspect_asset(target=None, audit: bool = True) -> dict:
    """Summarise an object (+ children), object list, collection or name (default ``HERO``).

    Returns ``{objects, object_count, mesh_count, size, bounds, min_z, max_z, triangles,
    materials: [{name, metallic, roughness, transmission, base_color, textures}],
    uv_layers, audit: {ok, fails, warns}}``.
    """
    objs = _resolve(target)
    meshes = sorted((o for o in objs if o.type in _MESHABLE), key=lambda o: o.name)
    info = {"objects": [o.name for o in objs], "object_count": len(objs), "mesh_count": len(meshes),
            "types": {}, "size": None, "bounds": None, "min_z": None, "max_z": None,
            "triangles": 0, "materials": [], "uv_layers": [], "audit": None}
    for o in objs:
        info["types"][o.type] = info["types"].get(o.type, 0) + 1
    if not meshes:
        return info
    bmin, bmax = C.evaluated_world_bounds(meshes)
    info.update(size=tuple(round(float(v), 6) for v in bmax - bmin),
                bounds=(tuple(round(float(v), 6) for v in bmin), tuple(round(float(v), 6) for v in bmax)),
                min_z=round(float(bmin.z), 6), max_z=round(float(bmax.z), 6),
                triangles=_triangles(meshes),
                materials=[_material_summary(m) for m in _materials(meshes)],
                uv_layers=_uv_layers(meshes))
    info["meshes_without_uv"] = [o.name for o in meshes if o.type == "MESH" and not o.data.uv_layers]
    if audit:
        info["audit"] = _audit_summary(G.audit_geometry(meshes))
    return info
