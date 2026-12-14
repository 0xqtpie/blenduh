"""Live Blender 5.3.1 verification for blenduh.uv_inspect (Tool 4).

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_uv_inspect.py -- [out_dir]

Every DeprecationWarning is an error and any other warning fails the run. Exits 3 on the
first failed check.
"""

import math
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
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_uv_test_")
os.makedirs(OUT, exist_ok=True)

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not cond:
        raise AssertionError(f"{name} {detail}")


def codes(v, key="fails"):
    return [i["code"] for i in v[key]]


def deselect_all():
    for o in bpy.context.view_layer.objects:
        o.select_set(False)


def add(op, name, **kw):
    deselect_all()
    op(**kw)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.name = name
    return obj


def s(v, *path):
    cur = v["stats"]
    for p in path:
        cur = cur[p]
    return cur


T0 = time.perf_counter()
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)

    import blenduh as B
    from blenduh import uv_inspect as U

    check("verbs exported on blenduh", all(hasattr(B, n) for n in
          ("analyze_uvs", "smart_unwrap_and_pack", "rasterize_uv_layout", "render_uv_diagnostic")))
    B.new_scene(engine="CYCLES", seed=3)
    scene = bpy.context.scene

    # ------------------------------------------------------------------ 1
    print("== 1. clean plane")
    plane = add(bpy.ops.mesh.primitive_plane_add, "CleanPlane", size=2.0)
    v = B.analyze_uvs(plane)
    print("   ", {k: s(v, k) for k in ("angle_stretch", "area_stretch", "overlap_pct", "packing_efficiency")})
    check("plane ok, no fails/warns", v["ok"] and not v["warns"], str(codes(v)) + str(codes(v, "warns")))
    check("plane angle stretch == 1.000", all(abs(s(v, "angle_stretch", k) - 1.0) < 1e-5 for k in ("median", "p95", "max")))
    check("plane area stretch == 1.000", all(abs(s(v, "area_stretch", k) - 1.0) < 1e-5 for k in ("median", "p95", "max")))
    check("plane blender area distortion == 0", abs(s(v, "blender_area_distortion", "max")) < 1e-6)
    check("plane 0 flipped / zero / oob", s(v, "flipped_tris") == 0 and s(v, "zero_area_uv_tris") == 0
          and s(v, "out_of_bounds_tris") == 0)
    check("plane overlap exactly 0 (top-left fill rule on shared diagonal)", s(v, "overlap_pct") == 0.0)
    check("plane packing 100%", abs(s(v, "packing_efficiency") - 100.0) < 1e-9, f"{s(v, 'packing_efficiency'):.3f}")
    check("plane texel density 1024 px/m (2 m plane, 2048 tex)",
          abs(s(v, "texel_density", "median") - 1024.0) < 1e-3 and s(v, "texel_density", "cv_pct") < 1e-6,
          f"{s(v, 'texel_density', 'median'):.3f}")
    check("plane 1 island", s(v, "islands") == 1)
    v_uvmissing_layer = B.analyze_uvs(plane, uv_layer="NoSuchLayer")
    check("named missing layer -> UV_MISSING", codes(v_uvmissing_layer)[:1] == ["UV_MISSING"])

    print("== 1b. respect_authored")
    plane["blenduh_uv_authored"] = True
    uv_before = np.empty(len(plane.data.loops) * 2, np.float32)
    plane.data.uv_layers.active.uv.foreach_get("vector", uv_before)
    r = B.smart_unwrap_and_pack(plane)
    uv_after = np.empty_like(uv_before)
    plane.data.uv_layers.active.uv.foreach_get("vector", uv_after)
    check("authored passing UVs skipped", r["skipped_authored"] and np.array_equal(uv_before, uv_after))

    # ------------------------------------------------------------------ 2
    print("== 2. non-uniform scale (4, 1, 1) cube")
    cube = add(bpy.ops.mesh.primitive_cube_add, "StretchedCube", size=2.0)
    cube.scale = (4.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    v = B.analyze_uvs(cube)
    kp95 = s(v, "angle_stretch", "p95")
    print("   ", codes(v), {k: s(v, k) for k in ("angle_stretch", "area_stretch")})
    check("world-space angle p95 ~= 4.0", abs(kp95 - 4.0) < 1e-3, f"{kp95:.5f}")
    check("UV_ANGLE_STRETCH FAIL", "UV_ANGLE_STRETCH" in codes(v) and not v["ok"])
    check("UV_UNAPPLIED_SCALE FAIL", "UV_UNAPPLIED_SCALE" in codes(v))
    check("Blender area distortion mean 0.3889 (research benchmark)",
          abs(s(v, "blender_area_distortion", "mean") - 0.38889) < 1e-3,
          f"{s(v, 'blender_area_distortion', 'mean'):.4f}")
    r = B.smart_unwrap_and_pack(cube, method="MINIMUM_STRETCH")
    a = r["after"]
    print("   ", r["summary"], r["seams"])
    check("scale applied", tuple(cube.scale) == (1.0, 1.0, 1.0))
    check("12 sharp edges auto-seamed", r["seams"]["seams_marked"] == 12 and r["seams"]["non_disk_regions"] == 0)
    check("after angle p95 ~= 1.0", s(a, "angle_stretch", "p95") < 1.01, f"{s(a, 'angle_stretch', 'p95'):.4f}")
    check("after ok, 6 islands, 0 flips, 0 overlap", a["ok"] and s(a, "islands") == 6
          and s(a, "flipped_tris") == 0 and s(a, "overlap_pct") == 0.0, str(codes(a)))
    check("improved", r["improved"] and r["fallback"] is None)
    check("uv sync restored", scene.tool_settings.use_uv_select_sync is True)

    # ------------------------------------------------------------------ 3
    print("== 3. bpy.ops.uv.cube_project flips 50%")
    cp = add(bpy.ops.mesh.primitive_cube_add, "CubeProject", size=2.0)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.cube_project()
    bpy.ops.object.mode_set(mode="OBJECT")
    v = B.analyze_uvs(cp)
    print("   ", codes(v), s(v, "flipped_tris"), f"overlap={s(v, 'overlap_pct'):.1f}%")
    check("cube_project: 6/12 tris flipped (50%)", s(v, "flipped_tris") == 6 and abs(s(v, "flipped_pct") - 50.0) < 1e-9)
    check("UV_FLIPPED_FACES FAIL", "UV_FLIPPED_FACES" in codes(v))
    check("cube_project overlapping islands -> UV_OVERLAP", "UV_OVERLAP" in codes(v) and s(v, "overlap_pct") > 50.0)

    # ------------------------------------------------------------------ 4
    print("== 4. UV sphere before/after SLIM")
    sph = add(bpy.ops.mesh.primitive_uv_sphere_add, "UVSphere", segments=32, ring_count=16, radius=1.0)
    bpy.ops.object.shade_smooth()
    sph_ref = add(bpy.ops.mesh.primitive_uv_sphere_add, "UVSphereRef", segments=32, ring_count=16, radius=1.0)
    sph_ref.location = (3.0, 0.0, 0.0)
    before = B.analyze_uvs(sph)
    b_k, b_a = s(before, "angle_stretch", "p95"), s(before, "area_stretch", "p95")
    print(f"    before angle p95 {b_k:.3f} area p95 {b_a:.3f} cv {s(before, 'texel_density', 'cv_pct'):.1f}% {codes(before)}")
    check("default sphere fails stretch", "UV_ANGLE_STRETCH" in codes(before) and "UV_AREA_STRETCH" in codes(before))
    check("default sphere: no overlap, no flips", s(before, "overlap_pct") == 0.0 and s(before, "flipped_tris") == 0)
    r = B.smart_unwrap_and_pack(sph, method="MINIMUM_STRETCH")
    a = r["after"]
    a_k, a_a = s(a, "angle_stretch", "p95"), s(a, "area_stretch", "p95")
    print(f"    after  angle p95 {a_k:.3f} area p95 {a_a:.3f} cv {s(a, 'texel_density', 'cv_pct'):.1f}% "
          f"islands {s(a, 'islands')} seams {r['seams']} {codes(a)} {codes(a, 'warns')} ({r['seconds']}s)")
    check("closed unseamed sphere got an equatorial cut", r["seams"]["plane_cuts"] >= 1
          and r["seams"]["non_disk_regions"] == 0 and s(a, "islands") == 2)
    # Percentiles are 3D-area-weighted (research/05 sec. 7: a pole sliver must not outvote the
    # surface), so the gate is the research SLIM benchmark itself (K p95 1.468, area p95 1.365).
    check("SLIM area p95 drops >= 20% to the research benchmark 1.365",
          a_a < 0.8 * b_a and abs(a_a - 1.365) < 0.03, f"{b_a:.3f} -> {a_a:.3f}")
    check("SLIM angle p95 drops >= 25% to the research benchmark 1.468",
          a_k < 0.75 * b_k and abs(a_k - 1.468) < 0.03, f"{b_k:.3f} -> {a_k:.3f}")
    check("texel CV drops", s(a, "texel_density", "cv_pct") < s(before, "texel_density", "cv_pct"))
    check("after: 0 flips, 0 zero-area, no overlap fail, in bounds", s(a, "flipped_tris") == 0
          and s(a, "zero_area_uv_tris") == 0 and "UV_OVERLAP" not in codes(a)
          and s(a, "out_of_bounds_tris") == 0)
    check("improved, no fallback", r["improved"] and r["fallback"] is None)

    print("== 4b. closed torus (genus 1) + UV-less icosphere")
    tor = add(bpy.ops.mesh.primitive_torus_add, "Torus", major_segments=48, minor_segments=16)
    r = B.smart_unwrap_and_pack(tor)
    a = r["after"]
    print("   ", r["seams"], r["summary"]["after"], codes(a))
    check("torus seams -> all disk regions", r["seams"]["non_disk_regions"] == 0 and r["fallback"] is None)
    check("torus after: 0 flips, 0 zero-area", s(a, "flipped_tris") == 0 and s(a, "zero_area_uv_tris") == 0)

    me = bpy.data.meshes.new("NoUVIco")
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.5, calc_uvs=False)
    bm.to_mesh(me)
    bm.free()
    ico = bpy.data.objects.new("NoUVIco", me)
    scene.collection.objects.link(ico)
    v = B.analyze_uvs(ico)
    check("no UV layer -> UV_MISSING", codes(v) == ["UV_MISSING"] and not v["ok"])
    r = B.smart_unwrap_and_pack(ico)
    check("UVMap created + unwrapped", r["uv_layer_created"] and ico.data.uv_layers.get("UVMap") is not None
          and s(r["after"], "flipped_tris") == 0 and r["improved"], str(r["summary"]))

    # ------------------------------------------------------------------ 5
    print("== 5. rasterize_uv_layout")
    lay = B.rasterize_uv_layout(sph, os.path.join(OUT, "sphere_layout.png"), size=1024)
    img = B.load_image_rgba_u8(lay["path"])
    check("layout PNG written", os.path.isfile(lay["path"]) and img.shape[1] == 1024 and img.shape[0] > 1024,
          f"{img.shape}")
    check("layout summary sane", lay["islands"] == 2 and lay["flipped_tris"] == 0 and lay["overlap_pct"] < 1.0
          and 20.0 < lay["packing_efficiency"] < 95.0, str({k: lay[k] for k in ("islands", "overlap_pct", "packing_efficiency")}))
    lay2 = B.rasterize_uv_layout(cp, os.path.join(OUT, "cube_project_layout.png"), size=512)
    img2 = B.load_image_rgba_u8(lay2["path"])
    mag = ((img2[..., 0] == 245) & (img2[..., 1] == 20) & (img2[..., 2] == 220)).sum()
    red = ((img2[..., 0] == 235) & (img2[..., 1] == 30) & (img2[..., 2] == 30)).sum()
    check("cube_project layout shows magenta flips + red overlaps", mag > 1000 and red > 0 and lay2["flipped_tris"] == 6,
          f"magenta={mag} red={red}")

    # ------------------------------------------------------------------ 6
    print("== 6. render_uv_diagnostic BOTH (+ restore)")
    user_mat = bpy.data.materials.new("UserPaint")
    sph_ref.data.materials.append(user_mat)
    obj_mat = bpy.data.materials.new("UserObjLevel")
    sph_ref.material_slots[0].link = "OBJECT"
    sph_ref.material_slots[0].material = obj_mat
    sph_ref.material_slots[0].link = "DATA"
    B.configure_color_management(scene, view_transform="AgX", look="AgX - Medium High Contrast", exposure=0.3)

    def snapshot(o):
        slots = []
        for sl in o.material_slots:
            link = sl.link
            sl.link = "OBJECT"
            om = sl.material
            sl.link = "DATA"
            dm = sl.material
            sl.link = link
            slots.append((link, om and om.name, dm and dm.name))
        vs = scene.view_settings
        return {
            "slots": slots, "mesh_mats": [m and m.name for m in o.data.materials],
            "cm": (vs.view_transform, vs.look, round(vs.exposure, 6), vs.gamma, scene.display_settings.display_device),
            "color_attrs": [c.name for c in o.data.color_attributes],
            "datablocks": (len(bpy.data.materials), len(bpy.data.images), len(bpy.data.scenes),
                           len(bpy.data.objects), len(bpy.data.cameras), len(bpy.data.worlds)),
            "scene": bpy.context.scene.name, "camera": scene.camera,
            "engine": scene.render.engine, "res": (scene.render.resolution_x, scene.render.resolution_y),
        }

    snap0 = snapshot(sph_ref)
    t = time.perf_counter()
    d = B.render_uv_diagnostic(sph_ref, os.path.join(OUT, "uv_diag_both.png"), mode="BOTH", quality="draft",
                               layout_2d_path=os.path.join(OUT, "uv_diag_layout.png"))
    dt = time.perf_counter() - t
    snap1 = snapshot(sph_ref)
    print(f"    {d['path']} {d['width']}x{d['height']} panels={d['panels']} p95={d['angle_p95']:.3f} ({dt:.1f}s)")
    check("diagnostic PNG with 3 labeled panels", os.path.isfile(d["path"]) and len(d["panels"]) == 3
          and d["panels"][0] == "COLOR_GRID CHECKER" and d["panels"][1].startswith("STRETCH HEATMAP (P95=")
          and d["panels"][2] == "2D UV LAYOUT" and d["width"] == 3 * 480 + 4 * 4)
    check("2D layout written", d["layout"] is not None and os.path.isfile(d["layout"]["path"]))
    for key in snap0:
        check(f"restored: {key}", snap0[key] == snap1[key], f"{snap0[key]} -> {snap1[key]}")
    check("no BlenduhUVStretch left / no temp datablocks",
          "BlenduhUVStretch" not in sph_ref.data.color_attributes
          and not any(n.name.startswith("Blenduh_") for coll in (bpy.data.materials, bpy.data.images,
                                                                bpy.data.scenes, bpy.data.worlds, bpy.data.objects)
                      for n in coll))
    sheet = B.load_image_rgba_u8(d["path"])
    # heatmap panel: sphere poles must be red-ish (stretched), checker panel must be colorful
    hx0 = 4 + 480 + 4
    heat = sheet[-484:-4, hx0:hx0 + 480, :3].astype(int)
    red_px = ((heat[..., 0] > 200) & (heat[..., 1] < 90) & (heat[..., 2] < 90)).sum()
    check("heatmap shows red stretch on default sphere", red_px > 200, f"red px={red_px}")
    chk = sheet[-484:-4, 4:484, :3].astype(int)
    check("checker panel colorful", (chk.max(-1) - chk.min(-1) > 80).sum() > 5000)

    print("== 6b. bit-exact heatmap colors under Standard")
    d2 = B.render_uv_diagnostic(plane, os.path.join(OUT, "uv_diag_plane_heat.png"), mode="HEATMAP")
    sheet2 = B.load_image_rgba_u8(d2["path"]).astype(int)
    exp = [round(B.linear_to_srgb(c) * 255) for c in (0.02, 0.12, 0.85)]
    hit = (np.abs(sheet2[..., :3] - np.array(exp)).max(-1) <= 1).sum()
    check("plane heatmap is exact Standard-view blue", hit > 20000, f"expected sRGB {exp}, matching px={hit}")
    check("scene color management still AgX", scene.view_settings.view_transform == "AgX"
          and abs(scene.view_settings.exposure - 0.3) < 1e-6)

    # cube_project flips local -X, -Z, +Y; turn the cube so -X/+Y face the 3/4 camera.
    cp.rotation_euler = (0.0, 0.0, math.pi)
    bpy.context.view_layer.update()
    d3 = B.render_uv_diagnostic(cp,os.path.join(OUT, "uv_diag_cube_project.png"), mode="BOTH")
    sheet3 = B.load_image_rgba_u8(d3["path"]).astype(int)
    expm = [round(B.linear_to_srgb(c) * 255) for c in (0.95, 0.02, 0.85)]
    mag = (np.abs(sheet3[..., :3] - np.array(expm)).max(-1) <= 1).sum()
    check("cube_project heatmap shows magenta flipped faces", mag > 5000, f"magenta px={mag}")
    check("cube_project had no slots -> slot removed again", len(cp.material_slots) == 0)

    other = [w for w in caught]

print("== warnings")
for w in other:
    print("  WARNING:", w.category.__name__, w.message)
check("zero warnings recorded", len(other) == 0, f"{len(other)} warnings")
print(f"\nALL {len(RESULTS)} CHECKS PASSED  out={OUT}  total={time.perf_counter() - T0:.1f}s")
